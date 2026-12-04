"""Offline tests: config generation, prompts and checks. Run: python -m unittest."""

import asyncio
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(
    MODEL_NAME="gemini-4-neon",
    MODEL_BASE_URL="http://gateway.test/v1",
    MODEL_API_KEY="k",
)

import checks  # noqa: E402
import prompts  # noqa: E402
import serve  # noqa: E402


class Relay:
  def mcp_url(self, name):
    return f"http://127.0.0.1:1/mcp/{name}"

  def env(self):
    return {"TASK_RELAY_URL": "http://127.0.0.1:1", "OPENAI_API_KEY": "x",
            "MODEL_API_KEY": "x", "GEMINI_API_KEY": "x", "PATH": "/bin"}


def session(servers=()):
  return types.SimpleNamespace(workdir="/app", mcp_servers=list(servers))


class ConfigTest(unittest.TestCase):

  def test_provider_is_chat_completions(self):
    cfg = serve.hermes_config(session(), Relay())
    self.assertEqual(cfg["model"]["default"], "gemini-4-neon")
    self.assertEqual(cfg["model"]["provider"], serve.PROVIDER)
    entry = cfg["providers"][serve.PROVIDER]
    self.assertEqual(entry["api_mode"], "chat_completions")
    self.assertEqual(entry["base_url"], "http://gateway.test/v1")
    self.assertNotIn("anthropic", cfg["providers"])

  def test_task_pieces(self):
    cfg = serve.hermes_config(session([{"name": "tools"}]), Relay())
    self.assertEqual(cfg["terminal"]["backend"], "task")
    self.assertEqual(cfg["agent"]["reasoning_effort"], "high")
    self.assertTrue(cfg["compression"]["enabled"])
    self.assertEqual(cfg["plugins"]["enabled"], ["task_env"])
    self.assertEqual(cfg["mcp_servers"]["tools"]["url"], "http://127.0.0.1:1/mcp/tools")
    self.assertEqual(cfg["auxiliary"]["compression"]["base_url"], "http://gateway.test/v1")

  def test_context_length_is_opt_in(self):
    self.assertNotIn("context_length", serve.model_config()["model"])
    os.environ["CONTEXT_LENGTH"] = "900000"
    try:
      self.assertEqual(serve.model_config()["model"]["context_length"], 900000)
      self.assertEqual(serve.summary_route()["context_length"], 900000)
    finally:
      del os.environ["CONTEXT_LENGTH"]

  def test_env_hides_provider_keys(self):
    env = serve.hermes_env(Relay(), pathlib.Path("/h"), "/app")
    self.assertEqual(env[serve.KEY_ENV], "k")
    self.assertEqual(env["TERMINAL_ENV"], "task")
    for name in ("OPENAI_API_KEY", "MODEL_API_KEY", "GEMINI_API_KEY"):
      self.assertNotIn(name, env)

  def test_run_budget(self):
    self.assertGreaterEqual(serve.run_budget(1), 1)
    self.assertAlmostEqual(serve.run_budget(3600) * 0.8, 3000, delta=1)  # wrap-up 600 s early


class SeamTest(unittest.TestCase):

  def test_prompt_passthrough_by_default(self):
    self.assertEqual(prompts.build_instruction("do it"), "do it")

  def test_prompt_notes_only_on_full_tasks(self):
    for short in (None, 0, 120, 899):
      self.assertEqual(prompts.build_instruction("do it", short), "do it")
    out = prompts.build_instruction("do it", 900)
    self.assertTrue(out.startswith(prompts.ENGINEERING_NOTES.strip()))
    self.assertTrue(out.endswith("do it"))
    for word in ("/tmp/constraints.md", "HARD", "NaN"):
      self.assertIn(word, out)

  def test_checks_never_empty_and_never_raise(self):
    self.assertEqual(checks.final_answer(" ok \n", "x"), ("ok", []))
    self.assertEqual(checks.final_answer("", "fallback")[0], "fallback")
    self.assertTrue(checks.final_answer("", "")[0])

    def boom(text):
      raise ValueError("bad")

    checks.CHECKS.append(boom)
    try:
      answer, warnings = checks.final_answer("keep me")
    finally:
      checks.CHECKS.remove(boom)
    self.assertEqual(answer, "keep me")
    self.assertIn("bad", warnings[0])


NL = bytes([10])


def xlsx(cell):
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as z:
    z.writestr("xl/workbook.xml", "<workbook/>")
    z.writestr("xl/worksheets/sheet1.xml", f"<sheetData><c><v>{cell}</v></c></sheetData>")
  return buf.getvalue()


def zipped(**files):
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w") as z:
    for name, data in files.items():
      z.writestr(name, data)
  return buf.getvalue()


class GateTest(unittest.TestCase):

  def run_gate(self, files):
    with tempfile.TemporaryDirectory() as d:
      for name, data in files.items():
        pathlib.Path(d, name).write_bytes(data)
      script = pathlib.Path(d, "..", "gate_test.py").resolve()
      script.write_text(checks.GATE_SCRIPT)
      try:
        out = subprocess.run([sys.executable, str(script), d, "3600"],
                             capture_output=True, text=True, check=True).stdout
      finally:
        script.unlink()
    return checks.parse_gate_output(out)

  def test_valid_files_pass(self):
    self.assertEqual(self.run_gate({
        "a.xlsx": xlsx("1.5"), "b.docx": zipped(**{"word/document.xml": "<w/>"}),
        "c.pdf": b"%PDF-1.7 x", "solution.py": b"x = 1" + NL,
        "model.ifc": NL.join([b"ISO-10303-21;", b"DATA;", b"END-ISO-10303-21;"]),
        "submission.zip": zipped(**{"ok.py": "y = 2"}), ".hidden.py": b"((",
    }), [])

  def test_broken_files_are_reported(self):
    defects = NL.decode().join(self.run_gate({
        "a.xlsx": xlsx("#DIV/0!"), "n.xlsx": xlsx("NaN"), "e.xlsx": b"",
        "b.docx": zipped(**{"word/document.xml": " "}), "c.pdf": b"nope",
        "solution.py": b"def (:", "model.ifc": b"ISO-10303-21;" + NL + b"DATA;",
        "bad.zip": b"not a zip", "inner.zip": zipped(**{"x.py": "def ("}),
    }))
    for expect in ("a.xlsx: Excel error #DIV/0!", "n.xlsx: NaN/Inf", "e.xlsx: is empty",
                   "b.docx", "c.pdf", "solution.py: Python syntax", "model.ifc: lacks",
                   "bad.zip: is not a valid zip", "inner.zip: inside x.py"):
      self.assertIn(expect, defects)

  def test_gate_never_raises(self):
    class Broken:
      workdir = "/app"
      async def write_file(self, *a):
        raise RuntimeError("boom")
    self.assertEqual(asyncio.run(checks.deterministic_gate(Broken(), 5)), [])
    self.assertEqual(checks.parse_gate_output("garbage {bad"), [])


class FakeSession:
  def __init__(self, timeout=3600, left=3000):
    self.limits = {"agent_timeout_sec": timeout}
    self.instruction, self.workdir, self.mcp_servers = "task", "/app", []
    self.cancelled = asyncio.Event()
    self.final_message, self.logs, self._left = "", [], left

  def time_left(self):
    return self._left

  async def log(self, text):
    self.logs.append(text)

  async def usage(self, *a, **k):
    pass


class ServeFlowTest(unittest.TestCase):

  def setUp(self):
    os.environ["ENABLE_ENG_VERIFIER"] = "0"
    self.runs, self.codes = [], []
    self.old = (serve.taskbridge.run_process, serve.RETRY_BACKOFF_SEC, serve.hermes_env,
                checks.deterministic_gate)
    serve.RETRY_BACKOFF_SEC = 0
    serve.hermes_env = lambda *a: {}
    serve.taskbridge.run_process = self.fake_process

  def tearDown(self):
    (serve.taskbridge.run_process, serve.RETRY_BACKOFF_SEC, serve.hermes_env,
     checks.deterministic_gate) = self.old

  async def fake_process(self, argv, session, on_line=None, **kw):
    code, events = self.codes.pop(0)
    self.runs.append(pathlib.Path(argv[argv.index("--query-file") + 1]).read_text())
    for _ in range(events):
      await on_line(b'{"type": "text", "text": "hi"}')
    if getattr(self, "texts", None):
      line = json.dumps({"type": "result", "text": self.texts.pop(0)})
      await on_line(line.encode())
    return types.SimpleNamespace(code=code, stderr="", stopped=False)

  def chat(self, session=None):
    with tempfile.TemporaryDirectory() as d:
      return asyncio.run(serve.chat(session or FakeSession(), Relay(), pathlib.Path(d), "q"))

  def test_zero_request_crash_retries_once(self):
    self.codes = [(1, 0), (0, 3)]
    done, events = self.chat()
    self.assertEqual((len(self.runs), done.code, events.count), (2, 0, 3))

  def test_crash_is_retried_only_once(self):
    self.codes = [(1, 0), (1, 0), (0, 1)]
    self.chat()
    self.assertEqual(len(self.runs), 2)

  def test_failure_after_requests_does_not_retry(self):
    self.codes = [(1, 2)]
    self.chat()
    self.assertEqual(len(self.runs), 1)

  def test_cancelled_does_not_retry(self):
    self.codes = [(1, 0)]
    session = FakeSession()
    session.cancelled.set()
    self.chat(session)
    self.assertEqual(len(self.runs), 1)

  def solve(self, session, gate_results):
    results = list(gate_results)
    async def gate(*a):
      return results.pop(0)
    checks.deterministic_gate = gate
    self.codes = [(0, 1)] * 3
    with tempfile.TemporaryDirectory():
      asyncio.run(serve.solve(session))

  def test_defects_trigger_one_fix_turn(self):
    self.solve(FakeSession(), [["/output/a.xlsx: Excel error #REF! in s"], ["still"]])
    self.assertEqual(len(self.runs), 2)
    self.assertIn("/output/a.xlsx: Excel error #REF!", self.runs[1])

  def test_clean_short_or_late_tasks_do_not_fix(self):
    self.solve(FakeSession(), [[]])
    self.assertEqual(len(self.runs), 1)
    self.runs.clear()
    self.solve(FakeSession(timeout=600), [])
    self.assertEqual(len(self.runs), 1)
    self.runs.clear()
    self.solve(FakeSession(left=200), [["x: bad"]])  # too little time to repair
    self.assertEqual(len(self.runs), 1)


class VerifierTest(ServeFlowTest):
  # inherit the fake process and helpers only, not the verifier-off tests
  test_zero_request_crash_retries_once = test_crash_is_retried_only_once = None
  test_failure_after_requests_does_not_retry = test_cancelled_does_not_retry = None
  test_defects_trigger_one_fix_turn = test_clean_short_or_late_tasks_do_not_fix = None

  def setUp(self):
    super().setUp()
    os.environ["ENABLE_ENG_VERIFIER"] = "1"
    self.texts = []
    self.gates = 0

  def tearDown(self):
    os.environ["ENABLE_ENG_VERIFIER"] = "0"
    super().tearDown()

  def run_flow(self, session, texts):
    self.texts = list(texts)
    async def gate(*a):
      self.gates += 1
      return []
    checks.deterministic_gate = gate
    self.codes = [(0, 1)] * 5
    return asyncio.run(serve.solve(session))

  def test_parse_verdict(self):
    self.assertEqual(checks.parse_verdict("x\nVERDICT: PASS"), ("PASS", ""))
    self.assertEqual(checks.parse_verdict("verdict: fail\n1. bad"), ("FAIL", "1. bad"))
    self.assertEqual(checks.parse_verdict("no verdict here"), ("PASS", ""))
    self.assertEqual(checks.parse_verdict(""), ("PASS", ""))

  def test_skips(self):
    self.run_flow(FakeSession(timeout=600), ["w"])
    self.assertEqual(len(self.runs), 1)
    self.runs.clear()
    self.run_flow(FakeSession(left=500), ["w"])
    self.assertEqual(len(self.runs), 1)
    self.runs.clear()
    os.environ["ENABLE_ENG_VERIFIER"] = "0"
    self.run_flow(FakeSession(), ["w"])
    self.assertEqual(len(self.runs), 1)
    self.runs.clear()
    os.environ["ENABLE_ENG_VERIFIER"] = "1"
    cancelled = FakeSession()
    cancelled.cancelled.set()
    self.run_flow(cancelled, ["w"])
    self.assertEqual(len(self.runs), 1)

  def test_pass_does_not_repair(self):
    answer = self.run_flow(FakeSession(), ["worker", "ok\nVERDICT: PASS"])
    self.assertEqual(len(self.runs), 2)
    self.assertIn("Peer-Review Engineer", self.runs[1])
    self.assertEqual(answer, "worker")

  def test_fail_triggers_one_repair_and_gate(self):
    answer = self.run_flow(
        FakeSession(), ["worker", "VERDICT: FAIL\n1. beam fails", "fixed"])
    self.assertEqual(len(self.runs), 3)
    self.assertIn("1. beam fails", self.runs[2])
    self.assertEqual(answer, "fixed")
    self.assertEqual(self.gates, 2)  # format gate + gate after repair

  def test_fail_without_time_does_not_repair(self):
    self.run_flow(FakeSession(left=500), ["w", "VERDICT: FAIL"])
    self.assertEqual(len(self.runs), 1)


if __name__ == "__main__":
  unittest.main()
