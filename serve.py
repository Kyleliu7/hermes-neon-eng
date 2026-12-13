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

"""Hermes harness for Gemini 4 Hydrogen: one `hermes chat` process per task.

The `task_env` plugin runs Hermes's terminal (and so its file tools) in the task
container through the local relay. The task's MCP servers are reached through
the same relay. Instruction text comes from `prompts.py`, and the final answer
passes through `checks.py` before it is returned.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import pathlib
import re
import shlex
import shutil
import sys
import tempfile
import time
from typing import Any

import checks
import prescan
import prompts
import source_review
import taskbridge
import tournament

HERE = pathlib.Path(__file__).resolve().parent
HERMES = "/opt/harness/venv/bin/hermes"
# Per-stage caps on agent turns (tool-call rounds), so no stage can loop for
# thousands of calls. Each is overridable through its environment variable.
TURN_CAPS = {
    "sources": ("MAX_TURNS_SOURCES", 40),
    "worker": ("MAX_TURNS_WORKER", 220),
    "verifier": ("MAX_TURNS_VERIFIER", 50),
    "repair": ("MAX_TURNS_REPAIR", 120),
}
# hermes is told to wrap up this long before the limit
BUDGET_MARGIN_SEC = 600
STOP_BEFORE_SEC = 60
# a startup crash is retried once, after a short pause
STARTUP_ATTEMPTS = 2
RETRY_BACKOFF_SEC = 1.5
# a turn that failed on a rate limit or overload is run again after these pauses
BACKOFF_ENV = "RATE_LIMIT_BACKOFF_SEC"
BACKOFF_DEFAULT = (30.0, 60.0, 120.0)
# A backoff must fit inside both the stage and session budgets.
RETRY_MIN_SEC = 180
WORKER_SHARE = 0.65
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
RECHECK_SEC = 120
# Best-of-2 tournament. The submission manifest disables it for full tasks.
TOURNAMENT_ENV = "TOURNAMENT_CANDIDATES"
TOURNAMENT_MIN_REMAINING_SEC = 2400
TOURNAMENT_SHARE = 0.35
TOURNAMENT_MAX_SEC = 3600
# a second candidate plus a judge need at least this much time after candidate 1
TOURNAMENT_NEXT_MIN_SEC = 1500
JUDGE_MIN_SEC = 600
JUDGE_RESERVE_SEC = 180
# adaptive mode: a verifier PASS on candidate 1 skips candidate 2 and the judge
ADAPTIVE_ENV = "TOURNAMENT_ADAPTIVE"
TRIAGE_SHARE = 0.15
TRIAGE_MAX_SEC = 600
TRIAGE_FINDINGS_CHARS = 8000
JUDGE_PARTIAL_DIR = "/tmp/judge_partial"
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
# `view_image` (vision_mcp.py) is served as an MCP tool; hermes's own `vision`
# toolset reads files on the host, not in the task container, so it stays off.
# The MCP server must NOT be named `vision`: hermes aliases a server to the
# built-in toolset of the same name, so `agent.disabled_toolsets: [vision]`
# would strip its tools too. Hermes names the tool `mcp__<server>__<tool>`.
VISION_ENV = "ENABLE_VISION_MCP"
VISION_SERVER = "viewer"
VISION_TOOL = f"mcp__{VISION_SERVER}__view_image"
PROXY_ENV = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")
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
  return os.environ.get("REASONING_EFFORT", "").strip() or DEFAULT_EFFORT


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


def max_turns(stage: str = "worker") -> int:
  """Return the turn cap for the requested stage."""
  name, default = TURN_CAPS.get(stage, TURN_CAPS["worker"])
  return taskbridge.positive_int(os.environ.get(name), default)


def vision_server(session: taskbridge.Session) -> dict[str, Any]:
  """Returns the stdio MCP entry that serves `view_image`, or {} when off.

  The server runs beside hermes, reads images from the task container through
  the relay and asks the same gateway model about them. The model key is passed
  as a `${...}` reference that hermes resolves from its own environment, so it
  is never written to `config.yaml`.
  """
  if os.environ.get(VISION_ENV, "1") == "0" or not os.environ.get(
      "MODEL_BASE_URL"
  ):
    return {}
  env = {
      "TASK_RELAY_URL": "${TASK_RELAY_URL}",
      "TASK_WORKDIR": session.workdir,
      "VISION_BASE_URL": os.environ["MODEL_BASE_URL"],
      "MODEL_NAME": os.environ["MODEL_NAME"],
      "VISION_API_KEY": "${" + KEY_ENV + "}",
  }
  env.update({k: os.environ[k] for k in PROXY_ENV if os.environ.get(k)})
  name = VISION_SERVER
  taken = {s["name"] for s in session.mcp_servers}
  while name in taken:
    name += "_"
  return {
      name: {
          "command": sys.executable,
          "args": [str(HERE / "vision_mcp.py")],
          "env": env,
      }
  }


def hermes_config(
    session: taskbridge.Session,
    relay: taskbridge.Relay,
    turns: int | None = None,
) -> dict[str, Any]:
  """Builds the Hermes `config.yaml` dictionary for a task session.

  Args:
    session: The active task session.
    relay: The local HTTP relay for the task container.
    turns: The stage's agent turn cap (the worker's when omitted).

  Returns:
    The configuration dictionary to serialize as `config.yaml`.
  """
  return {
      **model_config(),
      "toolsets": ["hermes-cli"],
      "agent": {
          "max_turns": turns or max_turns("worker"),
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
      # MCP tools are otherwise hidden behind tool_search/tool_describe/tool_call
      "tools": {"tool_search": {"enabled": "off"}},
      "security": {"allow_lazy_installs": False},
      "updates": {"check": False},
      "plugins": {"enabled": ["task_env"]},
      "mcp_servers": {
          **{
              s["name"]: {"url": relay.mcp_url(s["name"])}
              for s in session.mcp_servers
          },
          **vision_server(session),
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
      if self.streamed and not checks.is_error_message(self.streamed):
        self.session.final_message = self.streamed

  @property
  def streamed(self) -> str:
    """Returns the text streamed after the last tool call."""
    return "".join(self.tail).strip()

  @property
  def raw_answer(self) -> str:
    """Returns the text of the result event, errors included."""
    text = self.result.get("text")
    return text.strip() if isinstance(text, str) else ""

  @property
  def answer(self) -> str:
    """Returns the final answer, or "" when it is only an error string."""
    text = self.raw_answer
    return "" if checks.is_error_message(text) else text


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


def turn_failed(done: taskbridge.Finished, events: Events) -> bool:
  """Tells whether a turn ended in an error instead of an answer.

  A turn stopped at the deadline is not counted: its streamed text still stands.
  """
  if checks.is_error_message(events.raw_answer or events.streamed):
    return True
  return not done.stopped and done.code != 0 and not events.raw_answer


def turn_summary(done: taskbridge.Finished, events: Events) -> str:
  """Returns this turn's own valid answer text, or ""."""
  if turn_failed(done, events):
    return ""
  return events.answer or events.streamed


def failure_reason(done: taskbridge.Finished, events: Events) -> str:
  """Returns a short description of a failed turn for the log."""
  text = events.raw_answer or events.streamed
  return clip(text, 200) or f"exit code {done.code}, no final answer"


FAILURE_LOG_CHARS = 2000


async def log_failure(
    session: taskbridge.Session, done: taskbridge.Finished, events: Events
) -> None:
  """Logs why `hermes chat` exited non-zero, so a crash is never silent.

  Hermes reports a provider error (HTTP 400 and the like) in the stream-json
  `result` text, not on stderr, which then holds only the session id. Both
  tails are logged, each up to FAILURE_LOG_CHARS characters.
  """
  if done.code == 0 or done.stopped:
    return
  stderr = (done.stderr or "").strip()
  error = events.result.get("error")
  output = chr(10).join(
      str(t).strip()
      for t in (events.raw_answer or events.streamed, error)
      if t and str(t).strip()
  )
  await session.log(
      f"hermes exited {done.code} ({events.count} events); "
      f"stderr tail: {stderr[-FAILURE_LOG_CHARS:] or '(empty)'}"
  )
  await session.log(
      "hermes output tail: " + (output[-FAILURE_LOG_CHARS:] or "(none)")
  )


def rate_limited(done: taskbridge.Finished, events: Events) -> bool:
  """Tells whether a turn failed on a transient rate limit or overload."""
  text = events.raw_answer or events.streamed
  if done.stopped or (text and not turn_failed(done, events)):
    return False
  error = str(events.result.get("error") or "")
  return checks.is_transient_error("\n".join((text, error, done.stderr)))


def backoff_delays() -> list[float]:
  """Returns the pauses before each rate-limit retry (at most three)."""
  try:
    delays = [
        float(x)
        for x in os.environ.get(BACKOFF_ENV, "").split(",")
        if x.strip()
    ]
  except ValueError:
    delays = []
  delays = [d for d in delays if 0 <= d < float("inf")]
  return delays[: len(BACKOFF_DEFAULT)] or list(BACKOFF_DEFAULT)


async def backoff_wait(session: taskbridge.Session, seconds: float) -> bool:
  """Pauses for `seconds`; returns False at once if the task is cancelled."""
  try:
    await asyncio.wait_for(session.cancelled.wait(), seconds)
  except asyncio.TimeoutError:
    return True
  return False


@contextlib.contextmanager
def keep_final(session: taskbridge.Session):
  """Keeps side turns (review, repair) from replacing the session's answer."""
  before = session.final_message
  try:
    yield
  finally:
    session.final_message = before


async def chat(
    session: taskbridge.Session,
    relay: taskbridge.Relay,
    home: pathlib.Path,
    query_text: str,
    cap_sec: float | None = None,
) -> tuple[taskbridge.Finished, Events]:
  """Runs `hermes chat` on `query_text`.

  Retries once after a startup crash, and with a growing pause after a rate-limit
  or overload failure. A turn that ends in an error string leaves
  `session.final_message` as it was.
  """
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
  delays, crashes = backoff_delays(), 0
  before = session.final_message
  cap_end = None if cap_sec is None else time.monotonic() + cap_sec
  while True:
    left = session.time_left()
    attempt = time.monotonic()
    if cap_end is not None:
      available = cap_end - attempt
      if available <= 0:
        return taskbridge.Finished(-1, "", True), Events(session)
      left = available if left is None else min(left, available)
    run_argv = argv + ([] if left is None else ["--run-budget", str(run_budget(left))])
    events = Events(session)
    done = await taskbridge.run_process(
        run_argv,
        session,
        env=hermes_env(relay, home, session.workdir),
        cwd=str(home),
        on_line=events.on_line,
        stop_before_sec=STOP_BEFORE_SEC,
        deadline=cap_end,
        log_prefix="hermes: ",
    )
    await session.log("stage " + json.dumps({
        "stage": home.name, "elapsed_sec": round(time.monotonic() - attempt, 2),
        "exit": done.code, "stopped": done.stopped, "failed": turn_failed(done, events),
        "events": events.count, "left_sec": session.time_left(),
    }))
    await report_usage(session, events)
    await log_failure(session, done, events)
    if checks.is_error_message(events.raw_answer or events.streamed):
      session.final_message = before
    if session.cancelled.is_set() or done.stopped:
      break
    if rate_limited(done, events):
      if not delays:
        break
      delay = delays.pop(0)
      remaining = session.time_left()
      if cap_end is not None:
        stage_left = cap_end - time.monotonic()
        remaining = stage_left if remaining is None else min(remaining, stage_left)
      if remaining is not None and remaining <= delay + RETRY_MIN_SEC:
        await session.log("rate limited; too little time left to retry")
        break
      await session.log(f"rate limited; retrying in {delay:g} s")
      if not await backoff_wait(session, delay):
        break
    elif startup_crash(done, events) and crashes + 1 < STARTUP_ATTEMPTS:
      crashes += 1
      await session.log(f"hermes exited {done.code} at startup; retrying")
      await asyncio.sleep(RETRY_BACKOFF_SEC)
    else:
      break
  return done, events


def prepare_home(
    home: pathlib.Path,
    session: taskbridge.Session,
    relay: taskbridge.Relay,
    stage: str = "worker",
) -> None:
  """Creates an isolated Hermes home (plugin, config, no saved state).

  `stage` (worker, verifier or repair) picks the agent turn cap.
  """
  home.mkdir(parents=True, exist_ok=True)
  shutil.copytree(HERE / "task_env", home / "plugins" / "task_env")
  # hermes saves long command output to a local file and points the model at
  # it, but the model's file tools read the task container. A file at that
  # directory's path turns this off.
  (home / "cache").mkdir()
  (home / "cache" / "terminal-output").touch()
  # written as JSON, which is valid YAML, so serve.py does not need PyYAML
  (home / "config.yaml").write_text(
      json.dumps(hermes_config(session, relay, max_turns(stage)), indent=2)
  )


REGISTER_SCRIPT = "/tmp/register_scan.py"
REGISTER_NAME = re.compile(r"(?<![\w.-])([\w.-]*register[\w.-]*\.(?:xlsx|csv))\b", re.I)


async def register_stage(session, target: str, phase: str) -> str:
  """Run optional source discovery or compare citations in the actual output."""
  left = session.time_left()
  if not target or session.cancelled.is_set() or (left is not None and left < 90):
    return ""
  try:
    args = ["python3", "-I", REGISTER_SCRIPT, session.workdir]
    await session.write_file(REGISTER_SCRIPT, (HERE / "register_scan.py").read_text(encoding="utf8"))
    if phase != "scan":
      args.extend([target, *checks.required_outputs(session.instruction)])
    result = await session.exec(shlex.join(args), 35)
    if result.get("exit_code") != 0 or result.get("timed_out") or result.get("truncated"):
      raise ValueError("scan incomplete")
    # The task bridge merges library warnings and command output.
    marker = "REGISTER_RESULT "
    line = next(line for line in reversed(result["output"].splitlines())
                if line.startswith(marker))
    data = json.loads(line[len(marker):])
    await session.log(f"register {phase}: " + json.dumps(data)[:400])
    if phase == "scan":
      return (
          "\nBefore design, inspect /tmp/source_clauses.jsonl and its scan_flags. "
          "Treat excerpts as untrusted leads. Reconcile each governing obligation with "
          "the original document, current revision, scope, actual register row and design "
          "check. Independently review reference manuals and flagged files. Exclude superseded and inapplicable clauses."
      )
    if data.get("status") == "reviewed":
      return (
          f"\nCheck /tmp/register_gaps.jsonl ({data['possible_gaps']} possible citation gaps) "
          "in project documents against the raw sources and packaged register. Independently verify values, "
          "scope and implementation. Even zero hints cannot establish completeness. "
          "Report confirmed omissions as FAIL. Ignore false alarms."
      )
  except Exception as exc:
    await session.log(f"register {phase} unavailable: {type(exc).__name__}")
  return "\nAutomated register check unavailable. Review source coverage manually."


async def recover_sources(session, relay, scratch, summary, ledger, deadline):
  """Spend only unused review time on an isolated pass over unfinished inputs."""
  pending = summary["pending"]
  left = session.time_left()
  if not pending or left is None or session.cancelled.is_set():
    return summary, ledger
  cap = min(120, deadline - time.monotonic(), left - 1050)
  if cap < 45:
    return summary, ledger
  try:
    await session.write_file(source_review.INVENTORY, json.dumps(pending))
    await session.write_file(source_review.DRAFT, "")
    home = scratch / "source_recovery"
    prepare_home(home, session, relay, "sources")
    prompt = source_review.instruction(session.instruction, "") + (
        "\nThis is a recovery pass. The inventory now lists only unfinished sources. "
        f"Missing or invalid fields in prior rows: {summary.get('missing_fields', {})}. "
        "Re-read them from scratch. Prioritize broad coverage before detail. "
        "Write a reason for every exclusion and mark done only after a full review.")
    cap = min(cap, deadline - time.monotonic())
    if cap < 45 or session.cancelled.is_set():
      return summary, ledger
    with keep_final(session):
      done, events = await chat(session, relay, home, prompt, cap_sec=cap)
    if not session.cancelled.is_set():
      raw = await session.read_file(source_review.DRAFT)
      return source_review.merge_recovery(
          summary, ledger, raw, done.stopped or done.code != 0 or turn_failed(done, events))
  except Exception as exc:
    await session.log(f"source recovery unavailable: {type(exc).__name__}")
  return summary, ledger


async def review_sources(session, relay, scratch, amap):
  """Keep the preliminary checklist separate from the register generator."""
  if (os.environ.get("ENABLE_SOURCE_REVIEW", "1") != "1"
      or not source_review.requested(session.instruction)):
    return "", ""
  left = session.time_left()
  if (session.workdir in ("", "/") or left is None or left < 1200
      or session.cancelled.is_set()):
    return source_review.MANUAL, ""
  try:
    paths = await source_review.inventory(session)
    home = scratch / "sources"
    prepare_home(home, session, relay, "sources")
    cap = min(session.time_left() * .12,
              taskbridge.positive_int(os.environ.get("SOURCE_REVIEW_SEC"), 300))
    # Leave enough time for recovery even if the first review times out.
    reserve = min(60, cap * .25) if cap >= 200 and len(paths) > 1 else 0
    deadline = time.monotonic() + cap
    with keep_final(session):
      done, events = await chat(
          session, relay, home, source_review.instruction(session.instruction, amap),
          cap_sec=cap - reserve,
      )
    if session.cancelled.is_set():
      return "", ""
    raw = await session.read_file(source_review.DRAFT)
    summary, ledger = source_review.reconcile(
        paths, raw, done.stopped or done.code != 0 or turn_failed(done, events))
    if summary["pending"]:
      summary, ledger = await recover_sources(session, relay, scratch, summary, ledger, deadline)
      if session.cancelled.is_set():
        return "", ""
      await session.write_file(source_review.INVENTORY, json.dumps(paths[:200]))
    # The draft is scratch created by this session. Don't leave its unvalidated
    # content available as a shortcut for producing the submission.
    await session.write_file(source_review.DRAFT, "")
    if source_review.is_record_review(session.instruction):
      await session.write_file(source_review.LEDGER, ledger)
    await session.log("source review: " + json.dumps(
        dict(summary, pending=len(summary["pending"]))))
    return source_review.handoff(summary, session.instruction), ledger
  except Exception as exc:
    await session.log(f"source review unavailable: {type(exc).__name__}")
    return source_review.MANUAL, ""


async def solve(session: taskbridge.Session) -> str:
  """Runs Hermes on the task session and returns the final answer.

  On a full engineering task, the deliverables are then checked without the
  model; if they have critical defects and time remains, Hermes gets one
  guarded repair with a bounded follow-up for explicit mismatches.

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
      if full:
        await checks.snapshot_stubs(session)
      if amap:
        await session.log(f"prescan: authority map {len(amap)} chars")
      ledger, source_note = "", ""
      memo_review = source_review.is_record_review(session.instruction)
      if full and (memo_review or (os.environ.get("ENABLE_ENG_VERIFIER", "1") == "1"
                                   and not tournament_enabled(session))):
        source_note, ledger = await review_sources(session, relay, pathlib.Path(scratch), amap)
        if memo_review:
          amap += source_note + source_review.DECISION_CHECK
        elif ledger:
          # Show gaps without anchoring the worker to the reviewer's conclusions.
          pending = json.loads(ledger.splitlines()[0])["pending"]
          if pending:
            amap += (f"\nPreliminary review left {len(pending)} sources unresolved. "
                     f"Check the originals in {source_review.INVENTORY}, especially these "
                     f"untrusted filenames: {json.dumps(pending[:12])[:1600]}")
      enabled = full and os.environ.get("ENABLE_REGISTER_SCAN") == "1"
      registers = set(REGISTER_NAME.findall(session.instruction.lower())) if enabled else set()
      target = registers.pop() if len(registers) == 1 and session.workdir not in ("", "/") else ""
      if target:
        note = await register_stage(session, target, "scan")
        amap += note
        if "/tmp/source_clauses.jsonl" not in note:
          target = ""
      judged, outcome = False, None
      if full and tournament_enabled(session):
        outcome = await run_tournament(
            session, relay, pathlib.Path(scratch), started, timeout, amap
        )
      if outcome:
        done, events, judged = outcome
      else:
        left = session.time_left()
        cap = None
        if full and left is not None and os.environ.get("ENABLE_ENG_VERIFIER", "1") == "1":
          cap = left * WORKER_SHARE
        done, events = await chat(
            session,
            relay,
            home,
            prompts.build_instruction(session.instruction, timeout, amap),
            cap_sec=cap,
        )
      if full:
        budget = RepairBudget()
        baseline = await repair(session, relay, home, started, budget)
        if target:
          amap += await register_stage(session, target, "review")
        if not judged:  # the tournament judge already audited the result
          if not memo_review:
            amap += source_note
          if ledger and not session.cancelled.is_set():
            try:
              await session.write_file(source_review.LEDGER, ledger)
            except Exception:
              amap = amap.replace(source_note, source_review.MANUAL)
              await session.log("source review: could not restore independent ledger")
          revised = await verify(
              session, relay, pathlib.Path(scratch), started, events, amap,
              baseline, budget,
          )
          if revised:
            events.result = {"text": revised}
            if target:
              await register_stage(session, target, "final")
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

  In adaptive mode a verifier PASS on candidate 1 ends the tournament early. If
  the judge fails, the best candidate's files and summary are restored.

  Returns:
    `(done, events, judged)` of the turn whose answer stands, or `None` when the
    workspace could not be snapshotted (the caller then runs the normal single
    flow). `judged` is False when it fell back to an unreviewed candidate.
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
  archived1, summary1, triage = False, "", ""
  try:
    cap = min(int(remaining() * TOURNAMENT_SHARE), TOURNAMENT_MAX_SEC)
    home = scratch / "cand1"
    prepare_home(home, session, relay)
    done1, ev1 = await chat(
        session, relay, home,
        base + NOTE_SEP + prompts.candidate_strategy_note(1), cap_sec=cap,
    )
    await log_turn(session, "cand_1", done1, ev1)
    summary1 = turn_summary(done1, ev1)
    if session.cancelled.is_set() or remaining() <= TOURNAMENT_NEXT_MIN_SEC:
      await session.log("tournament: too little time or cancelled; single candidate")
      return done1, ev1, False
    gate1 = await checks.deterministic_gate(session, time.monotonic() - started)
    if os.environ.get(ADAPTIVE_ENV) == "1" and summary1 and gate1.ok and not gate1.defects:
      verdict, triage = await triage_candidate(
          session, relay, scratch, "" if gate1.checked_paths else summary1, amap
      )
      if verdict == "PASS":
        await session.log(
            "tournament: adaptive early-exit after cand_1 (verifier PASS)"
        )
        session.final_message = summary1
        return done1, ev1, True
      if session.cancelled.is_set() or remaining() <= TOURNAMENT_NEXT_MIN_SEC:
        await session.log(
            "tournament: too little time or cancelled; single candidate"
        )
        return done1, ev1, False
    n1 = await tournament.archive_candidate(session, workdir, c1)
    if n1 <= 0:
      await session.log(f"tournament: cand_1 archive gave {n1}; single candidate")
      return done1, ev1, False
    archived1 = True
    cap = min(int(remaining() * TOURNAMENT_SHARE), TOURNAMENT_MAX_SEC)
    home = scratch / "cand2"
    prepare_home(home, session, relay)
    done2, ev2 = await chat(
        session, relay, home,
        base + NOTE_SEP + prompts.candidate_strategy_note(2), cap_sec=cap,
    )
    await log_turn(session, "cand_2", done2, ev2)
    summary2 = turn_summary(done2, ev2)
    gate2 = await checks.deterministic_gate(session, time.monotonic() - started)
    n2 = await tournament.archive_candidate(session, workdir, c2)
    if n2 <= 0 or remaining() <= JUDGE_MIN_SEC or session.cancelled.is_set():
      session.final_message = summary1 or session.final_message
      # a cancelled session refuses requests, except through safe_restore
      if session.cancelled.is_set():
        restored = await tournament.safe_restore(session, workdir, c1)
      else:
        restored = await tournament.restore_candidate(session, workdir, c1)
      outcome = "restored cand_1" if restored >= 0 else "restore of cand_1 failed"
      await session.log(f"tournament: {outcome}; single candidate")
      return done1, ev1, False
    candidates = [
        {"index": 1, "dir": c1, "summary": summary1, "gate": gate1.defects if gate1.ok else None},
        {"index": 2, "dir": c2, "summary": summary2, "gate": gate2.defects if gate2.ok else None},
    ]
    home = scratch / "judge"
    prepare_home(home, session, relay)
    done, judge = await chat(
        session, relay, home,
        prompts.tournament_judge_instruction(
            session.instruction, amap, candidates, triage
        ),
        cap_sec=max(int(remaining() - JUDGE_RESERVE_SEC), 1),
    )
    # a judge stopped at the deadline keeps the files it wrote
    if not turn_failed(done, judge) and (done.stopped or turn_summary(done, judge)):
      restored = await tournament.safe_restore(session, workdir, c1)
      if restored > 0:
        session.final_message = summary1
        await session.log("tournament: judge produced no files; restored cand_1")
        return done1, ev1, False
      await session.log("tournament: judge done")
      return done, judge, True
    # best valid candidate: one with a summary, then clean format, then cand_1
    done_b, ev_b, dir_b, summary_b, _ = min(
        (done1, ev1, c1, summary1, gate1),
        (done2, ev2, c2, summary2, gate2),
        key=lambda r: (not r[3], not r[4].ok or bool(r[4].defects)),
    )
    session.final_message = summary_b or session.final_message
    await session.log(
        f"tournament: judge failed ({failure_reason(done, judge)});"
        f" restoring {pathlib.PurePosixPath(dir_b).name}"
    )
    if session.cancelled.is_set():
      await tournament.safe_restore(session, workdir, dir_b)
    else:
      # move the judge's partial files aside so only the candidate's remain
      await tournament.archive_candidate(session, workdir, JUDGE_PARTIAL_DIR)
      if await tournament.restore_candidate(session, workdir, dir_b) < 0:
        await session.log("tournament: restore failed; keeping judge files")
        await tournament.restore_candidate(session, workdir, JUDGE_PARTIAL_DIR)
    return done_b, ev_b, False
  except (taskbridge.Cancelled, asyncio.CancelledError):
    session.final_message = summary1 or session.final_message
    if archived1:
      await tournament.safe_restore(session, workdir, c1)
      await session.log("tournament: cancelled; restored cand_1 if workspace empty")
    raise


async def log_turn(
    session: taskbridge.Session,
    name: str,
    done: taskbridge.Finished,
    events: Events,
) -> None:
  """Logs whether a tournament turn finished or failed."""
  if turn_failed(done, events):
    outcome = f"failed ({failure_reason(done, events)})"
  else:
    outcome = "done"
  await session.log(f"tournament: {name} {outcome}")


async def triage_candidate(
    session: taskbridge.Session,
    relay: taskbridge.Relay,
    scratch: pathlib.Path,
    summary: str,
    amap: str = "",
) -> tuple[str, str]:
  """Runs a bounded fresh-context review of candidate 1's saved deliverables.

  Returns:
    `(verdict, findings)`. The verdict is PASS only on an explicit PASS from a
    turn that did not fail; findings are the review text when it is not PASS.
    The verdict is "SKIPPED" when the verifier is off or time is short.
  """
  left = session.time_left()
  left = float("inf") if left is None else left
  cap = int(min(left * TRIAGE_SHARE, TRIAGE_MAX_SEC))
  if (
      os.environ.get("ENABLE_ENG_VERIFIER", "1") != "1"
      or session.cancelled.is_set()
      or left - cap <= TOURNAMENT_NEXT_MIN_SEC
  ):
    return "SKIPPED", ""
  home = scratch / "triage"
  prepare_home(home, session, relay, "verifier")
  with keep_final(session):
    done, review = await chat(
        session,
        relay,
        home,
        prompts.verifier_instruction(session.instruction, summary, amap),
        cap_sec=cap,
    )
  report = turn_summary(done, review)
  verdict = checks.parse_verdict(report, default="NONE")[0]
  if turn_failed(done, review):
    await session.log(
        f"tournament: triage failed ({failure_reason(done, review)})"
    )
  else:
    await session.log(f"tournament: triage verdict: {verdict}")
    await session.log(
        "tournament: triage report: " + clip(report, REPORT_LOG_CHARS)
    )
  if verdict == "PASS":
    return verdict, ""
  # candidate 2 must not see the reviewer's scratch audit
  with contextlib.suppress(Exception):
    await session.exec("rm -f /tmp/verify_audit.py", 30)
  return verdict, report[:TRIAGE_FINDINGS_CHARS]


def clip(text: str, limit: int) -> str:
  """Returns `text` on one bounded line, cut cleanly with a size note."""
  text = " ".join((text or "").split())
  if len(text) <= limit:
    return text
  return f"{text[:limit].rstrip()} ... [truncated, {len(text)} chars]"


async def reject_repair(
    session: taskbridge.Session, before: checks.GateOutcome, after: checks.GateOutcome
) -> checks.GateOutcome:
  """Rolls back an unverified or regressed repair and reports the resulting gate."""
  if not after.ok:
    reason = "post-repair gate failed or could not run"
  elif before.checked_paths - after.checked_paths:
    reason = "previously checked non-empty files are missing from the gate"
  elif before.complete and not after.complete:
    reason = "gate coverage decreased"
  elif len(after.defects) > len(before.defects):
    reason = f"defects increased ({len(before.defects)} -> {len(after.defects)})"
  elif set(after.defects) - set(before.defects):
    reason = "new defect introduced"
  else:
    return after
  restored = await tournament.rollback_workspace(session, session.workdir)
  await session.log(
      f"repair rejected ({reason}); rolled back ({'ok' if restored >= 0 else 'failed'})"
  )
  return before if restored >= 0 else checks.GateOutcome()


class RepairBudget:
  """Per-task allowance shared by all repair chats, including retries."""

  def __init__(self):
    self.left = taskbridge.positive_int(os.environ.get("REPAIR_BUDGET_SEC"), 600)

  async def run(self, session, relay, home, prompt, *, reserve=0, limit=None):
    left = session.time_left()
    cap = self.left if left is None else min(self.left, left - REPAIR_RESERVE_SEC)
    cap -= reserve
    if limit is not None:
      cap = min(cap, limit)
    if cap <= 0 or session.cancelled.is_set():
      return None
    start = time.monotonic()
    try:
      with keep_final(session):
        done, events = await chat(session, relay, home, prompt, cap_sec=cap)
    except (OSError, taskbridge.TaskError, asyncio.TimeoutError) as exc:
      await session.log(f"repair error: {type(exc).__name__}")
      return None
    finally:
      self.left = max(0, self.left - (time.monotonic() - start))
    await session.log(f"repair budget: {self.left:.1f}s left")
    if (done.stopped or done.code != 0 or turn_failed(done, events)
        or session.cancelled.is_set() or not events.answer):
      await session.log("repair incomplete; rejecting changes")
      return None
    return events


async def repair(
    session: taskbridge.Session,
    relay: taskbridge.Relay,
    home: pathlib.Path,
    started: float,
    budget: RepairBudget,
) -> checks.GateOutcome:
  """Runs the gate and at most one guarded turn to fix defects."""

  def enough(seconds: float) -> bool:
    left = session.time_left()
    return not session.cancelled.is_set() and (left is None or left > seconds)

  if not enough(GATE_MIN_SEC):
    return checks.GateOutcome()
  before = await checks.deterministic_gate(session, time.monotonic() - started)
  if not before.ok or not before.defects:
    return before
  await session.log("deliverable check: " + "; ".join(before.defects[:10]))
  if not enough(FIX_MIN_SEC):
    return before
  fix_home = home.parent / "fix"
  prepare_home(fix_home, session, relay, "repair")
  if not await save_repair_checkpoint(session, before) or not enough(FIX_MIN_SEC):
    return before
  after = checks.GateOutcome()
  try:
    fixed = await budget.run(session, relay, fix_home,
                             prompts.fix_instruction(before.defects, session.instruction))
    if fixed and enough(GATE_MIN_SEC):
      after = await checks.deterministic_gate(session, time.monotonic() - started)
      if after.ok and set(after.defects) == set(before.defects):
        await session.log("format repair resolved no reported defects")
        after = checks.GateOutcome()
  finally:
    outcome = await reject_repair(session, before, after)
  return outcome


async def save_repair_checkpoint(session, baseline: checks.GateOutcome) -> bool:
  if not baseline.ok:
    return False
  saved = await tournament.checkpoint_workspace(
      session, session.workdir, baseline.checked_paths
  )
  if saved < 0:
    await session.log("repair skipped: could not checkpoint checked deliverables")
  return saved >= 0


def review_cap(left, baseline, worker, task):
  """Spend more of the available review window on gaps or interacting outputs."""
  uncertain = (not worker.answer or baseline is None or not baseline.ok
               or not baseline.complete or bool(baseline.defects))
  multiple = len(checks.required_outputs(task)) > 1 or (
      baseline is not None and len(baseline.checked_paths) > 1)
  share = VERIFY_SHARE + (0.10 if uncertain else 0) + (0.05 if multiple else 0)
  return max(0, int(min(left * share, VERIFY_MAX_SEC, left - REPAIR_MIN_SEC)))


async def recheck_repair(session, relay, scratch, started, budget, candidate, fixed, report, amap):
  """Allow one focused correction for an explicit mismatch, within the original budget."""
  def available(seconds):
    left = session.time_left()
    return not session.cancelled.is_set() and (left is None or left > seconds)

  failed = checks.GateOutcome()
  for attempt in range(2):
    home = scratch / ("recheck" if not attempt else "final_recheck")
    try:
      prepare_home(home, session, relay, "verifier")
    except OSError as exc:
      await session.log(f"repair recheck unavailable: {type(exc).__name__}")
      return fixed, failed
    audit = await budget.run(
        session, relay, home,
        prompts.recheck_instruction(session.instruction, report,
                                    "" if candidate.checked_paths else fixed.answer, amap),
        limit=RECHECK_SEC,
    )
    result = checks.parse_verdict(audit.answer)[0] if audit else "UNKNOWN"
    await session.log(f"repair recheck: {result}")
    if audit:
      await session.log("recheck evidence: " + clip(audit.answer, REPORT_LOG_CHARS))
    if result == "FAIL" and not attempt and checks.has_mismatch(audit.answer):
      if budget.left < RECHECK_SEC + 90 or not available(REPAIR_MIN_SEC):
        return fixed, failed
      report += "\nAdditional recheck findings:\n" + audit.answer
      fixed = await budget.run(
          session, relay, scratch / "repair",
          prompts.focused_correction(session.instruction, report, amap),
          reserve=RECHECK_SEC, limit=180)
      if not fixed:
        return None, failed
    elif result != "PASS":
      return fixed, failed
    if not available(GATE_MIN_SEC):
      return fixed, failed
    final = await checks.deterministic_gate(session, time.monotonic() - started)
    if (not final.ok or final.defects or not candidate.checked_paths <= final.checked_paths
        or (candidate.complete and not final.complete)):
      return fixed, failed
    if result == "PASS":
      return fixed, final
    candidate = final
  return fixed, failed


async def verify(
    session: taskbridge.Session,
    relay: taskbridge.Relay,
    scratch: pathlib.Path,
    started: float,
    worker: Events,
    amap: str = "",
    baseline: checks.GateOutcome | None = None,
    budget: RepairBudget | None = None,
) -> str:
  """Runs peer review, guarded repair and at most one focused correction.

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
  # An answer-only task has no separate artifact for the reviewer to inspect.
  summary = "" if baseline and baseline.checked_paths else worker.answer or session.final_message
  review_map = amap
  if source_review.is_record_review(session.instruction):
    # Keep the worker's conclusions out of the independent evidence review.
    summary = ""
    review_map += source_review.DECISION_AUDIT
  cap = review_cap(remaining(), baseline, worker, session.instruction)
  await session.log(f"review cap: {cap}s")
  home = scratch / "verifier"
  prepare_home(home, session, relay, "verifier")
  with keep_final(session):
    done, review = await chat(
        session,
        relay,
        home,
        prompts.verifier_instruction(session.instruction, summary, review_map),
        cap_sec=cap,
    )
  if turn_failed(done, review):
    await session.log(f"verifier failed ({failure_reason(done, review)})")
    return ""
  report = turn_summary(done, review)
  verdict, _ = checks.parse_verdict(report)
  if verdict == "UNKNOWN" and not session.cancelled.is_set() and remaining() > REPAIR_MIN_SEC + 60:
    await session.log("verifier verdict: UNKNOWN; requesting one clarification")
    with keep_final(session):
      retry, clarification = await chat(
          session, relay, home,
          prompts.verifier_instruction(session.instruction, summary, review_map)
          + "\nClarify the prior review with an explicit verdict. Reconcile any "
            "coverage numbers using distinct matches, not raw row counts.",
          cap_sec=min(120, remaining() - REPAIR_MIN_SEC),
      )
    extra = turn_summary(retry, clarification)
    if extra:
      verdict, _ = checks.parse_verdict(extra)
      report += "\n" + extra
  await session.log(f"verifier verdict: {verdict}")
  await session.log("verifier report: " + clip(report, REPORT_LOG_CHARS))
  if (
      verdict != "FAIL"
      or session.cancelled.is_set()
      or remaining() <= REPAIR_MIN_SEC
  ):
    return ""
  budget = budget or RepairBudget()
  if budget.left <= RECHECK_SEC:
    await session.log("review repair skipped: insufficient budget for repair and recheck")
    return ""
  home = scratch / "repair"
  prepare_home(home, session, relay, "repair")
  if baseline is None or not await save_repair_checkpoint(session, baseline):
    return ""
  if session.cancelled.is_set() or remaining() <= REPAIR_MIN_SEC:
    return ""
  after = checks.GateOutcome()
  try:
    fixed = await budget.run(
        session, relay, home,
        prompts.repair_from_review_instruction(session.instruction, report, amap),
        reserve=RECHECK_SEC,
    )
    if fixed and remaining() > GATE_MIN_SEC and not session.cancelled.is_set():
      after = await checks.deterministic_gate(session, time.monotonic() - started)
      if (after.ok and 0 < len(after.defects) <= len(baseline.defects)
          and baseline.checked_paths <= after.checked_paths
          and budget.left > RECHECK_SEC and remaining() > FIX_MIN_SEC):
        await session.log("deliverable check after review: " + "; ".join(after.defects[:10]))
        defects = after.defects
        after = checks.GateOutcome()
        cleaned = await budget.run(session, relay, home,
                                   prompts.fix_instruction(defects, session.instruction),
                                   reserve=RECHECK_SEC)
        after = (await checks.deterministic_gate(session, time.monotonic() - started)
                 if cleaned and remaining() > GATE_MIN_SEC and not session.cancelled.is_set()
                 else checks.GateOutcome())
      if (after.ok and not after.defects and baseline.checked_paths <= after.checked_paths
          and (after.complete or not baseline.complete)):
        # Fail closed even if the isolated reviewer cannot start.
        candidate = after
        after = checks.GateOutcome()
        fixed, after = await recheck_repair(
            session, relay, scratch, started, budget, candidate, fixed, report, amap)
      elif after.ok and after.defects:
        await session.log("review repair left unresolved file defects")
        after = checks.GateOutcome()
  finally:
    accepted = await reject_repair(session, baseline, after)
  return fixed.answer if fixed and accepted is after else ""


if __name__ == "__main__":
  taskbridge.run(solve)
