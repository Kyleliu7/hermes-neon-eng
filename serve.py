# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Hermes harness for Gemini 4 Neon: one `hermes chat` process per task.

The `task_env` plugin runs Hermes's terminal (and so its file tools) in the task
container through the local relay. The task's MCP servers are reached through
the same relay. Instruction text comes from `prompts.py`, and the final answer
passes through `checks.py` before it is returned.
"""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import shutil
import tempfile
import time
from typing import Any

import checks
import prescan
import prompts
import taskbridge
import tournament

HERE = pathlib.Path(__file__).resolve().parent
HERMES = "/opt/harness/venv/bin/hermes"
# hermes's own default turn cap: the task's time limit is what ends a run
MAX_TURNS = 500
# hermes is told to wrap up this long before the limit
BUDGET_MARGIN_SEC = 600
STOP_BEFORE_SEC = 60
# a startup crash is retried once, after a short pause
STARTUP_ATTEMPTS = 2
RETRY_BACKOFF_SEC = 1.5
# deliverable check needs this much time left; a repair turn needs more
GATE_MIN_SEC = 180
FIX_MIN_SEC = 300
# independent verifier: needs this much time left; a FAIL verdict triggers one
# repair turn when more than REPAIR_MIN_SEC remains (always leaving a reserve)
VERIFY_MIN_REMAINING_SEC = 600
VERIFY_SHARE = 0.35
VERIFY_MAX_SEC = 1800
# verifier report lines kept in serve.log
REPORT_LOG_CHARS = 1500
REPAIR_MIN_SEC = 420
REPAIR_RESERVE_SEC = 180
# best-of-2 tournament (v5): TOURNAMENT_CANDIDATES=2 turns it on
TOURNAMENT_ENV = "TOURNAMENT_CANDIDATES"
TOURNAMENT_MIN_REMAINING_SEC = 2400
TOURNAMENT_SHARE = 0.35
TOURNAMENT_MAX_SEC = 3600
# a second candidate plus a judge need at least this much time after candidate 1
TOURNAMENT_NEXT_MIN_SEC = 1500
JUDGE_MIN_SEC = 600
JUDGE_RESERVE_SEC = 180
NOTE_SEP = chr(10) * 2 + "---" + chr(10) * 2
# Gemini is reached through the gateway's OpenAI Chat Completions endpoint
# (MODEL_BASE_URL). hermes keeps each tool call's Gemini thought signature
# (`extra_content`) and sends it back on its own, so no patch is needed.
PROVIDER = "task-model"
KEY_ENV = "TASK_MODEL_API_KEY"
# Gemini takes `high` at most (the gateway default); REASONING_EFFORT overrides.
DEFAULT_EFFORT = "high"
# Model window pinned in config only when CONTEXT_LENGTH is set; otherwise hermes
# looks it up (and falls back to a cautious guess for an unknown model).
CONTEXT_ENV = "CONTEXT_LENGTH"
# side calls (the compressor's summary) may think silently for minutes
AUX_TIMEOUT_SEC = 1800
# model calls: request timeout, and how long a stream may stay silent
REQUEST_TIMEOUT_SEC = 3600
STREAM_IDLE_SEC = 1800
TIMEOUTS = {
    "request_timeout_seconds": REQUEST_TIMEOUT_SEC,
    "stale_timeout_seconds": STREAM_IDLE_SEC,
}
TIMEOUT_ENV = {
    "HERMES_API_TIMEOUT": str(REQUEST_TIMEOUT_SEC),
    "HERMES_STREAM_STALE_TIMEOUT": str(STREAM_IDLE_SEC),
    "HERMES_API_CALL_STALE_TIMEOUT": str(STREAM_IDLE_SEC),
    "HERMES_STREAM_READ_TIMEOUT": str(STREAM_IDLE_SEC),
}
# turns a delegated subagent may take (hermes's default is 250)
DELEGATE_MAX_ITERATIONS = 50
# Toolsets switched off: they need the internet, a display or a person, keep
# state between runs, or are not needed for one task in a container.
DISABLED_TOOLSETS = [
    "web",
    "search",
    "x_search",
    "browser",
    "vision",
    "video",
    "image_gen",
    "video_gen",
    "tts",
    "memory",
    "session_search",
    "cronjob",
    "clarify",
    "code_execution",
    "computer_use",
    "kanban",
    "connections",
]
# Environment names hermes would use to pick a provider by itself.
HIDDEN_ENV_PREFIXES = (
    "OPENAI_",
    "MODEL_",
    "ANTHROPIC_",
    "GEMINI_",
    "GOOGLE_",
)


def reasoning_effort() -> str:
  """Returns the reasoning level hermes asks the model for."""
  return os.environ.get("REASONING_EFFORT") or DEFAULT_EFFORT


def run_budget(left: float) -> int:
  """Computes the time budget in seconds passed to Hermes.

  Hermes emits a wrap-up notice at 80% of `--run-budget`. Dividing the desired
  wrap-up time by 0.8 triggers that notice `BUDGET_MARGIN_SEC` (or 40% of
  remaining time on short tasks) before the deadline, ahead of `run_process`
  stopping Hermes at `STOP_BEFORE_SEC`.

  Args:
    left: Remaining task time in seconds.

  Returns:
    The time budget in seconds (at least 1).
  """
  wrap_up = taskbridge.time_share(left, BUDGET_MARGIN_SEC, fraction=0.4)
  return max(1, int(wrap_up / 0.8))


def model_config() -> dict[str, Any]:
  """Returns the `model` and `providers` entries of `config.yaml`."""
  model: dict[str, Any] = {
      "default": os.environ["MODEL_NAME"],
      "provider": PROVIDER,
  }
  context = taskbridge.positive_int(os.environ.get(CONTEXT_ENV), 0)
  if context:
    model["context_length"] = context
  entry = {
      "base_url": os.environ["MODEL_BASE_URL"],
      "key_env": KEY_ENV,
      "api_mode": "chat_completions",
      **TIMEOUTS,
  }
  return {"model": model, "providers": {PROVIDER: entry}}


def summary_route() -> dict[str, Any]:
  """Returns the `auxiliary.compression` entry (context-compaction summaries)."""
  route = {
      "provider": "custom",
      "model": os.environ["MODEL_NAME"],
      "base_url": os.environ["MODEL_BASE_URL"],
      "key_env": KEY_ENV,
      "timeout": AUX_TIMEOUT_SEC,
      "no_progress_timeout": AUX_TIMEOUT_SEC,
  }
  context = taskbridge.positive_int(os.environ.get(CONTEXT_ENV), 0)
  if context:
    route["context_length"] = context
  return route


def hermes_config(
    session: taskbridge.Session, relay: taskbridge.Relay
) -> dict[str, Any]:
  """Builds the Hermes `config.yaml` dictionary for a task session.

  Args:
    session: The active task session.
    relay: The local HTTP relay for the task container.

  Returns:
    The configuration dictionary to serialize as `config.yaml`.
  """
  return {
      **model_config(),
      "toolsets": ["hermes-cli"],
      "agent": {
          "max_turns": MAX_TURNS,
          "disabled_toolsets": DISABLED_TOOLSETS,
          "reasoning_effort": reasoning_effort(),
      },
      "memory": {"memory_enabled": False, "user_profile_enabled": False},
      "compression": {"enabled": True, "threshold": 0.85},
      "terminal": {"backend": "task", "cwd": session.workdir, "timeout": 180},
      "delegation": {"max_iterations": DELEGATE_MAX_ITERATIONS},
      "checkpoints": {"enabled": False},
      "auxiliary": {
          "title_generation": {"enabled": False},
          "compression": summary_route(),
          "vision": {"timeout": AUX_TIMEOUT_SEC},
      },
      "curator": {"enabled": False},
      "security": {"allow_lazy_installs": False},
      "updates": {"check": False},
      "plugins": {"enabled": ["task_env"]},
      "mcp_servers": {
          s["name"]: {"url": relay.mcp_url(s["name"])}
          for s in session.mcp_servers
      },
  }


class Events:
  """Collects Hermes stream-json events and tracks the latest response text.

  The text emitted after the last tool call is stored as the session's final
  message so far, so a cancelled task or an early exit still has an answer. The
  `result` event holds the final answer and token counts.
  """

  def __init__(self, session: taskbridge.Session):
    self.session, self.result, self.tail, self.count = session, {}, [], 0

  async def on_line(self, line: bytes) -> None:
    """Processes one line of stream-json output from Hermes."""
    try:
      event = json.loads(line)
    except ValueError:
      return
    kind = event.get("type") if isinstance(event, dict) else None
    self.count += isinstance(event, dict)
    if kind == "result":
      self.result = event
    elif kind in ("tool_use", "tool_result"):
      self.tail = []
    elif kind == "text" and isinstance(event.get("text"), str):
      self.tail.append(event["text"])
      self.session.final_message = (
          "".join(self.tail).strip() or self.session.final_message
      )

  @property
  def answer(self) -> str:
    """Returns the final answer text from the result event."""
    text = self.result.get("text")
    return text.strip() if isinstance(text, str) else ""


def hermes_env(
    relay: taskbridge.Relay, home: pathlib.Path, workdir: str
) -> dict[str, str]:
  """Builds the environment of the `hermes` process.

  Hermes gets the model key only as `KEY_ENV`, so it cannot pick a provider on
  its own from OPENAI_*, ANTHROPIC_*, GEMINI_* or similar variables.
  """
  env = {
      k: v
      for k, v in relay.env().items()
      if not k.startswith(HIDDEN_ENV_PREFIXES)
  }
  env.update(
      {KEY_ENV: os.environ.get("MODEL_API_KEY", "")},
      **TIMEOUT_ENV,
      HERMES_HOME=str(home),
      TERMINAL_ENV="task",
      TERMINAL_CWD=workdir,
      TASK_WORKDIR=workdir,
      TASKBRIDGE_DIR=str(HERE),
      NO_COLOR="1",
      TERM="dumb",
  )
  return env


async def report_usage(session: taskbridge.Session, events: Events) -> None:
  """Reports the token counts of one `hermes chat` run, if it gave any."""
  tokens = events.result.get("tokens")
  if isinstance(tokens, dict) and tokens:
    n = {k: v for k, v in tokens.items() if isinstance(v, int)}
    # input_tokens counts cached prompt tokens too
    read = n.get("cache_read", 0)
    await session.usage(
        os.environ["MODEL_NAME"],
        cache_read_tokens=read,
        output_tokens=n.get("output", 0),
        input_tokens=n.get("input", 0) + read + n.get("cache_write", 0),
    )


def startup_crash(done: taskbridge.Finished, events: Events) -> bool:
  """Tells whether `hermes chat` died before doing anything (retry is safe).

  Hermes v0.22.2 sometimes dies at startup with a `_DeadlockError` in
  `tools.environments.base`: a non-zero exit with no stream event at all.
  """
  return done.code > 0 and events.count == 0


async def chat(
    session: taskbridge.Session,
    relay: taskbridge.Relay,
    home: pathlib.Path,
    query_text: str,
    cap_sec: float | None = None,
) -> tuple[taskbridge.Finished, Events]:
  """Runs `hermes chat` on `query_text`; retries once after a startup crash."""
  query = home / "task.md"
  query.write_text(query_text)
  argv = [
      HERMES,
      "--yolo",
      "chat",
      "--query-file",
      str(query),
      "--format",
      "stream-json",
      "--model",
      os.environ["MODEL_NAME"],
      "--provider",
      PROVIDER,
      "--ignore-rules",
      "--source",
      "tool",
  ]
  for attempt in range(STARTUP_ATTEMPTS):
    left = session.time_left()
    if left is not None and cap_sec is not None:
      left = min(left, cap_sec)
    run_argv = argv + ([] if left is None else ["--run-budget", str(run_budget(left))])
    events = Events(session)
    done = await taskbridge.run_process(
        run_argv,
        session,
        env=hermes_env(relay, home, session.workdir),
        cwd=str(home),
        on_line=events.on_line,
        stop_before_sec=STOP_BEFORE_SEC,
        log_prefix="hermes: ",
    )
    await report_usage(session, events)
    if (
        attempt + 1 == STARTUP_ATTEMPTS
        or session.cancelled.is_set()
        or not startup_crash(done, events)
    ):
      break
    await session.log(f"hermes exited {done.code} at startup; retrying")
    await asyncio.sleep(RETRY_BACKOFF_SEC)
  return done, events


def prepare_home(
    home: pathlib.Path, session: taskbridge.Session, relay: taskbridge.Relay
) -> None:
  """Creates an isolated Hermes home (plugin, config, no saved state)."""
  home.mkdir(parents=True, exist_ok=True)
  shutil.copytree(HERE / "task_env", home / "plugins" / "task_env")
  # hermes saves long command output to a local file and points the model at
  # it, but the model's file tools read the task container. A file at that
  # directory's path turns this off.
  (home / "cache").mkdir()
  (home / "cache" / "terminal-output").touch()
  # written as JSON, which is valid YAML, so serve.py does not need PyYAML
  (home / "config.yaml").write_text(
      json.dumps(hermes_config(session, relay), indent=2)
  )


async def solve(session: taskbridge.Session) -> str:
  """Runs Hermes on the task session and returns the final answer.

  On a full engineering task, the deliverables are then checked without the
  model; if they have critical defects and time remains, Hermes gets one
  targeted repair turn.

  Args:
    session: The active task session.

  Returns:
    The final message produced by Hermes, after `checks.final_answer`.
  """
  started = time.monotonic()
  timeout = session.limits.get("agent_timeout_sec")
  full = isinstance(timeout, (int, float)) and timeout >= prompts.FULL_TASK_SEC
  with tempfile.TemporaryDirectory(
      prefix="hermes-", ignore_cleanup_errors=True
  ) as scratch:
    home = pathlib.Path(scratch) / "worker"
    async with taskbridge.Relay(session) as relay:
      prepare_home(home, session, relay)
      amap = await prescan.authority_map(session, timeout)
      if amap:
        await session.log(f"prescan: authority map {len(amap)} chars")
      judged, outcome = False, None
      if full and tournament_enabled(session):
        outcome = await run_tournament(
            session, relay, pathlib.Path(scratch), started, timeout, amap
        )
      if outcome:
        done, events, judged = outcome
      else:
        done, events = await chat(
            session,
            relay,
            home,
            prompts.build_instruction(session.instruction, timeout, amap),
        )
      if full:
        await repair(session, relay, home, started)
        if not judged:  # the tournament judge already audited the result
          revised = await verify(
              session, relay, pathlib.Path(scratch), started, events, amap
          )
          if revised:
            events.result = {"text": revised}
  answer, warnings = checks.final_answer(
      events.answer or session.final_message,
      f"hermes exited with code {done.code} without a final answer.",
  )
  for warning in warnings:
    await session.log(f"check: {warning}")
  return answer


def tournament_enabled(session: taskbridge.Session) -> bool:
  """Tells whether the best-of-2 tournament runs on this (full) task."""
  want = taskbridge.positive_int(os.environ.get(TOURNAMENT_ENV), 1)
  left = session.time_left()
  return (
      want >= 2
      and left is not None
      and left > TOURNAMENT_MIN_REMAINING_SEC
      and not session.cancelled.is_set()
  )


async def run_tournament(
    session: taskbridge.Session,
    relay: taskbridge.Relay,
    scratch: pathlib.Path,
    started: float,
    timeout: float | None,
    amap: str = "",
) -> tuple[taskbridge.Finished, Events, bool] | None:
  """Runs two isolated candidates, then an adversarial judge/synthesizer.

  Returns:
    `(done, events, judged)` of the last turn, or `None` when the workspace
    could not be snapshotted (the caller then runs the normal single flow).
    `judged` is False when it fell back to a single candidate.
  """

  def remaining() -> float:
    left = session.time_left()
    return float("inf") if left is None else left

  workdir = session.workdir
  c1, c2 = tournament.CAND_DIRS[1], tournament.CAND_DIRS[2]
  if not await tournament.snapshot_baseline(session, workdir):
    await session.log("tournament: snapshot failed; single candidate")
    return None
  base = prompts.build_instruction(session.instruction, timeout, amap)
  archived1 = False
  try:
    cap = min(int(remaining() * TOURNAMENT_SHARE), TOURNAMENT_MAX_SEC)
    home = scratch / "cand1"
    prepare_home(home, session, relay)
    done1, ev1 = await chat(
        session, relay, home,
        base + NOTE_SEP + prompts.candidate_strategy_note(1), cap_sec=cap,
    )
    summary1 = ev1.answer or session.final_message
    if session.cancelled.is_set() or remaining() <= TOURNAMENT_NEXT_MIN_SEC:
      await session.log("tournament: cand_1 done; too little time, single candidate")
      return done1, ev1, False
    gate1 = await checks.deterministic_gate(session, time.monotonic() - started)
    n1 = await tournament.archive_candidate(session, workdir, c1)
    if n1 <= 0:
      await session.log(f"tournament: cand_1 archive gave {n1}; single candidate")
      return done1, ev1, False
    archived1 = True
    await session.log(f"tournament: cand_1 done ({n1} files)")
    cap = min(int(remaining() * TOURNAMENT_SHARE), TOURNAMENT_MAX_SEC)
    home = scratch / "cand2"
    prepare_home(home, session, relay)
    done2, ev2 = await chat(
        session, relay, home,
        base + NOTE_SEP + prompts.candidate_strategy_note(2), cap_sec=cap,
    )
    summary2 = ev2.answer or session.final_message
    gate2 = await checks.deterministic_gate(session, time.monotonic() - started)
    n2 = await tournament.archive_candidate(session, workdir, c2)
    await session.log(f"tournament: cand_2 done ({n2} files)")
    if n2 <= 0 or remaining() <= JUDGE_MIN_SEC or session.cancelled.is_set():
      await tournament.restore_candidate(session, workdir, c1)
      await session.log("tournament: restored cand_1; single candidate")
      return done1, ev1, False
    candidates = [
        {"index": 1, "dir": c1, "summary": summary1, "gate": gate1},
        {"index": 2, "dir": c2, "summary": summary2, "gate": gate2},
    ]
    home = scratch / "judge"
    prepare_home(home, session, relay)
    done, judge = await chat(
        session, relay, home,
        prompts.tournament_judge_instruction(session.instruction, amap, candidates),
        cap_sec=max(int(remaining() - JUDGE_RESERVE_SEC), 1),
    )
    await tournament.safe_restore(session, workdir, c1)
    await session.log("tournament: judge done")
    return done, judge, True
  except (taskbridge.Cancelled, asyncio.CancelledError):
    if archived1:
      await tournament.safe_restore(session, workdir, c1)
      await session.log("tournament: cancelled; restored cand_1 if workspace empty")
    raise


def clip(text: str, limit: int) -> str:
  """Returns `text` on one bounded line, cut cleanly with a size note."""
  text = " ".join((text or "").split())
  if len(text) <= limit:
    return text
  return f"{text[:limit].rstrip()} ... [truncated, {len(text)} chars]"


async def repair(
    session: taskbridge.Session,
    relay: taskbridge.Relay,
    home: pathlib.Path,
    started: float,
) -> None:
  """Checks the deliverables; runs at most one Hermes turn to fix defects."""

  def enough(seconds: float) -> bool:
    left = session.time_left()
    return not session.cancelled.is_set() and (left is None or left > seconds)

  if not enough(GATE_MIN_SEC):
    return
  defects = await checks.deterministic_gate(session, time.monotonic() - started)
  if not defects:
    return
  await session.log("deliverable check: " + "; ".join(defects[:10]))
  if not enough(FIX_MIN_SEC):
    return
  await chat(session, relay, home, prompts.fix_instruction(defects))
  if enough(GATE_MIN_SEC):
    left = await checks.deterministic_gate(session, time.monotonic() - started)
    await session.log(f"deliverable check after fix: {len(left)} defects")


async def verify(
    session: taskbridge.Session,
    relay: taskbridge.Relay,
    scratch: pathlib.Path,
    started: float,
    worker: Events,
    amap: str = "",
) -> str:
  """Runs a fresh-context peer review and at most one repair turn on FAIL.

  Returns:
    The repair turn's final answer, or "" when the worker's answer stands.
  """
  if os.environ.get("ENABLE_ENG_VERIFIER", "1") != "1":
    return ""

  def remaining() -> float:
    left = session.time_left()
    return float("inf") if left is None else left

  if session.cancelled.is_set() or remaining() <= VERIFY_MIN_REMAINING_SEC:
    return ""
  summary = worker.answer or session.final_message
  cap = min(int(remaining() * VERIFY_SHARE), VERIFY_MAX_SEC)
  home = scratch / "verifier"
  prepare_home(home, session, relay)
  _, review = await chat(
      session,
      relay,
      home,
      prompts.verifier_instruction(session.instruction, summary, amap),
      cap_sec=cap,
  )
  report = review.answer or session.final_message
  verdict, _ = checks.parse_verdict(report)
  await session.log(f"verifier verdict: {verdict}")
  await session.log("verifier report: " + clip(report, REPORT_LOG_CHARS))
  if (
      verdict != "FAIL"
      or session.cancelled.is_set()
      or remaining() <= REPAIR_MIN_SEC
  ):
    return ""
  home = scratch / "repair"
  prepare_home(home, session, relay)
  _, fixed = await chat(
      session,
      relay,
      home,
      prompts.repair_from_review_instruction(
          session.instruction, report, amap
      ),
      cap_sec=max(int(remaining() - REPAIR_RESERVE_SEC), 1),
  )
  if remaining() > GATE_MIN_SEC and not session.cancelled.is_set():
    defects = await checks.deterministic_gate(
        session, time.monotonic() - started
    )
    if defects and remaining() > FIX_MIN_SEC:
      await session.log("deliverable check after review: " + "; ".join(defects[:10]))
      await chat(session, relay, home, prompts.fix_instruction(defects))
  return fixed.answer


if __name__ == "__main__":
  taskbridge.run(solve)
