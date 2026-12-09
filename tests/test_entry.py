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
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(
    MODEL_NAME="gemini-4-hydrogen",
    MODEL_BASE_URL="http://gateway.test/v1",
    MODEL_API_KEY="k",
)

import checks  # noqa: E402
import prescan  # noqa: E402
import prompts  # noqa: E402
import serve  # noqa: E402
import tournament  # noqa: E402


class Relay:
  def mcp_url(self, name):
    return f"http://127.0.0.1:1/mcp/{name}"

  def env(self):
    return {"TASK_RELAY_URL": "http://127.0.0.1:1", "OPENAI_API_KEY": "x",
            "MODEL_API_KEY": "x", "GEMINI_API_KEY": "x", "PATH": "/bin"}


def session(servers=()):
  return types.SimpleNamespace(workdir="/app", mcp_servers=list(servers))


class ConfigTest(unittest.TestCase):

  def test_stream_idle_timeout(self):
    self.assertEqual(serve.STREAM_IDLE_SEC, 1800)
    cfg = serve.hermes_config(session(), Relay())
    self.assertEqual(cfg["providers"][serve.PROVIDER]["stale_timeout_seconds"], serve.STREAM_IDLE_SEC)
    self.assertEqual(cfg["providers"][serve.PROVIDER]["request_timeout_seconds"], serve.REQUEST_TIMEOUT_SEC)
    env = serve.hermes_env(Relay(), pathlib.Path("/h"), "/app")
    for name in ("HERMES_STREAM_STALE_TIMEOUT", "HERMES_API_CALL_STALE_TIMEOUT",
                 "HERMES_STREAM_READ_TIMEOUT"):
      self.assertEqual(env[name], str(serve.STREAM_IDLE_SEC))
    self.assertEqual(env["HERMES_API_TIMEOUT"], str(serve.REQUEST_TIMEOUT_SEC))

  def test_provider_is_chat_completions(self):
    cfg = serve.hermes_config(session(), Relay())
    self.assertEqual(cfg["model"]["default"], "gemini-4-hydrogen")
    self.assertEqual(cfg["model"]["provider"], serve.PROVIDER)
    entry = cfg["providers"][serve.PROVIDER]
    self.assertEqual(entry["api_mode"], "chat_completions")
    self.assertEqual(entry["base_url"], "http://gateway.test/v1")
    self.assertNotIn("anthropic", cfg["providers"])

  def test_task_pieces(self):
    with mock.patch.dict(os.environ, REASONING_EFFORT=""):
      cfg = serve.hermes_config(session([{"name": "tools"}]), Relay())
    self.assertEqual(cfg["terminal"]["backend"], "task")
    self.assertEqual(cfg["agent"]["reasoning_effort"], "high")
    self.assertTrue(cfg["compression"]["enabled"])
    self.assertEqual(cfg["plugins"]["enabled"], ["task_env"])
    self.assertEqual(cfg["mcp_servers"]["tools"]["url"], "http://127.0.0.1:1/mcp/tools")
    self.assertEqual(cfg["auxiliary"]["compression"]["base_url"], "http://gateway.test/v1")

  def test_max_reasoning_effort_override(self):
    with mock.patch.dict(os.environ, MODEL_NAME="stealth/tinsel-alpha", REASONING_EFFORT="max"):
      cfg = serve.hermes_config(session(), Relay())
    self.assertEqual(cfg["model"]["default"], "stealth/tinsel-alpha")
    self.assertEqual(cfg["agent"]["reasoning_effort"], "max")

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
    for word in ("/tmp/spec_suite.py", "HARD", "NaN", "Phase 3", "Phase 4"):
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


def ifc(*products):
  return b"\n".join([b"ISO-10303-21;", *(p.encode() for p in products), b"END-ISO-10303-21;"])


IFC_STUB = '''
from pathlib import Path
from types import SimpleNamespace


class Representation:
    def __init__(self, identifier, status, offset):
        self.RepresentationIdentifier = identifier
        self.status = status
        self.offset = float(offset)

    def is_a(self, name):
        return name == "IfcShapeRepresentation"


class Product:
    def __init__(self, number, row):
        self.number = number
        reps = [Representation(*item.split(":")) for item in row.split("|")] if row else []
        self.Representation = SimpleNamespace(Representations=reps) if reps else None

    def is_a(self):
        return "IfcProduct"

    def id(self):
        return self.number


class Model:
    def __init__(self, rows):
        self.rows = rows

    def by_type(self, name):
        assert name == "IfcProduct"
        return [Product(i, row) for i, row in enumerate(self.rows, 1)]


def open(path):
    rows = Path(path).read_text().splitlines()[1:-1]
    if rows == ["invalid"]:
        raise ValueError("invalid IFC data")
    return Model(rows)
'''

IFC_GEOM_STUB = '''
import time
from types import SimpleNamespace


class settings(dict):
    def set(self, key, value):
        self[key] = value


def create_shape(settings, product, body):
    assert settings == {"use-world-coords": True, "convert-back-units": False}
    assert body in product.Representation.Representations
    assert body.RepresentationIdentifier.lower() == "body"
    if body.status == "broken":
        raise RuntimeError("tessellation failed")
    if body.status == "slow":
        time.sleep(30)
        raise RuntimeError("tessellation failed after timeout")
    x = body.offset
    verts = [x, 0, 0, x + 1, 0, 0, x, 1, 0, x, 0, 1]
    if body.status == "tiny":
        verts = [v * 0.001 for v in verts]
    if body.status == "empty":
        verts = []
    if body.status in ("nan", "inf"):
        verts[0] = float(body.status)
    return SimpleNamespace(geometry=SimpleNamespace(verts=verts))
'''


class GateTest(unittest.TestCase):

  def run_gate(self, files, *, geometry=False, script_text=checks.GATE_SCRIPT):
    with tempfile.TemporaryDirectory() as d:
      root = pathlib.Path(d)
      workdir = root / "work"
      workdir.mkdir()
      for name, data in files.items():
        (workdir / name).write_bytes(data)
      stub = root / "modules" / "ifcopenshell"
      stub.mkdir(parents=True)
      (stub / "__init__.py").write_text(
          IFC_STUB if geometry else "raise ModuleNotFoundError('ifcopenshell')\n",
          encoding="utf-8",
      )
      if geometry:
        (stub / "geom.py").write_text(IFC_GEOM_STUB, encoding="utf-8")
      script = root / "gate_test.py"
      script.write_text(script_text, encoding="utf-8")
      out = subprocess.run([sys.executable, str(script), str(workdir), "3600"],
                           env={**os.environ, "PYTHONPATH": str(stub.parent)},
                           capture_output=True, text=True, check=True, timeout=60).stdout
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

  def test_ifc_body_tessellation_defects(self):
    defects = self.run_gate({
        "model.ifc": ifc("", "Axis:broken:0", "Body:valid:0",
                         "Axis:valid:0|Body:broken:0", "Body:empty:0",
                         "Body:nan:0", "Body:inf:0"),
        "invalid.ifc": ifc("invalid"),
    }, geometry=True)
    self.assertEqual(len(defects), 5)
    for number in (4, 5, 6, 7):
      self.assertIn(f"model.ifc: IfcProduct #{number}: no tessellatable Body", "\n".join(defects))
    self.assertIn("invalid.ifc: IFC could not be parsed", "\n".join(defects))

  def test_ifc_unit_collapse_uses_world_space_centroids(self):
    defects = self.run_gate({
        "collapsed.ifc": ifc(*(f"Body:valid:{i / 1000}" for i in range(5))),
        "spread.ifc": ifc(*(f"Body:valid:{i}" for i in range(5))),
        "tiny.ifc": ifc(*(["Body:tiny:0"] * 5)),
        "few.ifc": ifc(*(["Body:valid:0"] * 4)),
    }, geometry=True)
    self.assertEqual(len(defects), 1)
    self.assertIn("collapsed.ifc: unit-scale or placement collapse suspected", defects[0])
    self.assertIn("centroid span of 0.004 m", defects[0])

  def test_ifc_product_cap_counts_only_body_products(self):
    defects = self.run_gate({
        "model.ifc": ifc(*(["Axis:broken:0"] * 400),
                         *(f"Body:valid:{i}" for i in range(399)),
                         "Body:broken:0", "Body:broken:0"),
    }, geometry=True)
    self.assertEqual(len(defects), 1)
    self.assertIn("#800: no tessellatable Body", defects[0])

  def test_ifc_timeout_preserves_fast_defects(self):
    script = checks.GATE_SCRIPT.replace(
        "IFC_MAX_PRODUCTS, IFC_FILE_SEC, IFC_TOTAL_SEC = 400, 20, 50",
        "IFC_MAX_PRODUCTS, IFC_FILE_SEC, IFC_TOTAL_SEC = 400, 0.5, 50",
    )
    defects = self.run_gate({
        "model.ifc": ifc("Body:slow:0"), "bad.py": b"def (:",
    }, geometry=True, script_text=script)
    self.assertEqual(len(defects), 1)
    self.assertIn("bad.py: Python syntax error", defects[0])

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


EML = "Date: {d}\nFrom: a@x.test\nSubject: {s}\n\n{b}"


class PrescanTest(unittest.TestCase):

  def scan(self, files, limit=prescan.MAX_CHARS):
    with tempfile.TemporaryDirectory() as d:
      for name, data in files.items():
        p = pathlib.Path(d, name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else data.encode())
      out = subprocess.run([sys.executable, "-c", prescan.SCAN_SCRIPT, d, str(limit)],
                           capture_output=True, check=True).stdout
    self.assertNotIn(b"\r", out)
    return out.decode("utf-8")

  def test_eml_sorted_oldest_first(self):
    out = self.scan({
        "new.eml": EML.format(d="Wed, 05 Mar 2025 09:00:00 +0000", s="Addendum", b="This supersedes the load"),
        "old.eml": EML.format(d="Mon, 03 Feb 2025 09:00:00 +0000", s="Kickoff", b="hi"),
    })
    self.assertLess(out.index("Kickoff"), out.index("Addendum"))
    self.assertIn("Date: 2025-02-03 09:00 | From: a@x.test | To:  | Subject: Kickoff", out)
    self.assertIn("mentions: supersedes", out)
    self.assertNotIn("Cc:", out)

  def test_eml_routing_and_folded_cc_truncation(self):
    message = (
        "Date: Wed, 05 Mar 2025 09:00:00 +0000\r\n"
        "From: origin@example.test\r\nTo: recipient@example.test\r\n"
        "Cc: reviewer@example.test,\r\n " + "x" * 100 + "@example.test\r\n"
        "Subject: Revision\r\n\r\n"
    )
    out = self.scan({"routing.eml": message})
    self.assertIn("From: origin@example.test | To: recipient@example.test", out)
    self.assertIn("Cc: reviewer@example.test... | Subject: Revision", out)

  def test_xlsx_sheets_and_revision_flags(self):
    wb = '<workbook xmlns="urn:x"><sheets><sheet name="Loads_Rev2"/><sheet name="BOM"/></sheets></workbook>'
    out = self.scan({
        "m.xlsx": zipped(**{"xl/workbook.xml": wb}), "plan_R1.pdf": b"%PDF",
        "plan_R2_superseded.pdf": b"%PDF", ".hid/x.pdf": b"%PDF", "bad.xlsx": b"nope",
    })
    self.assertIn("m.xlsx: Loads_Rev2, BOM", out)
    self.assertIn("plan_R1.pdf -> r1", out)
    self.assertIn("superseded", out)
    self.assertIn("m.xlsx [sheet Loads_Rev2] -> rev2", out)
    self.assertIn(".pdf x2", out)
    self.assertNotIn("hid", out)
    self.assertNotIn("bad.xlsx:", out.split("Workbook sheets:")[1])

  def test_output_is_bounded(self):
    files = {f"doc_v{i}_{'x' * 120}.pdf": b"%PDF" for i in range(400)}
    out = self.scan(files)
    self.assertLessEqual(len(out), 5500)
    for limit in (800, 7000):
      out = self.scan(files, limit=limit)
      self.assertLessEqual(len(out), min(limit, 5500))
      self.assertIn("truncated", out)

  def test_clean_bounds_and_rejects_garbage(self):
    self.assertEqual(prescan.clean("Traceback boom"), "")
    self.assertEqual(prescan.clean(None), "")
    big = "PROJECT INVENTORY\n" + "line\n" * 5000
    self.assertLessEqual(len(prescan.clean(big)), prescan.MAX_CHARS)
    self.assertEqual(prescan.clean("PROJECT INVENTORY\r\nline"), "PROJECT INVENTORY\nline")

  def test_authority_map_fallbacks(self):
    class S:
      workdir = "/app"
      def __init__(self, fail=False, out="PROJECT INVENTORY ok"):
        self.fail, self.out, self.calls = fail, out, 0
      async def write_file(self, *a):
        self.calls += 1
        if self.fail:
          raise RuntimeError("boom")
      async def exec(self, *a, **k):
        return {"output": self.out}
    run = lambda s, t: asyncio.run(prescan.authority_map(s, t))
    self.assertEqual(run(S(), 900), "PROJECT INVENTORY ok")
    short = S()
    self.assertEqual((run(short, 899), run(short, None), short.calls), ("", "", 0))
    self.assertEqual(run(S(fail=True), 3600), "")
    self.assertEqual(run(S(out="junk"), 3600), "")


class PromptsV4Test(unittest.TestCase):

  def test_map_injected_only_on_full_tasks(self):
    amap = "PROJECT INVENTORY MAP"
    self.assertEqual(prompts.build_instruction("do", 600, amap), "do")
    full = prompts.build_instruction("do", 900, amap)
    self.assertIn(amap, full)
    self.assertLess(full.index(amap), full.index("---"))
    self.assertNotIn("PROJECT INVENTORY", prompts.build_instruction("do", 900))

  def test_verifier_and_repair_wording(self):
    v = prompts.verifier_instruction("T", "S", "MAPTEXT")
    for word in ("MAPTEXT", "/tmp/spec_suite.py", "/tmp/verify_audit.py", "MISSING", "VERDICT: PASS"):
      self.assertIn(word, v)
    r = prompts.repair_from_review_instruction("T", "REPORT", "MAPTEXT")
    for word in ("MAPTEXT", "REPORT", "/tmp/spec_suite.py", "FULL suite", "optimization"):
      self.assertIn(word, r)
    self.assertNotIn("MAPTEXT", prompts.verifier_instruction("T", "S"))

  def test_no_task_specific_references(self):
    text = "\n".join((
        prompts.build_instruction("task", prompts.FULL_TASK_SEC),
        prompts.verifier_instruction("task", ""),
        prompts.repair_from_review_instruction("task", ""),
        prompts.candidate_strategy_note(2),
        prompts.tournament_judge_instruction("task", "", []),
        prescan.SCAN_SCRIPT,
        checks.GATE_SCRIPT,
    ))
    for word in ("artifacts/", "artifacts" + chr(92), "dev grader", "dev-grader", "dev_grader"):
      self.assertNotIn(word, text.lower())
    self.assertNotRegex(text, r"\b[A-Z]\d{2}\b")


class LoggingWiringTest(VerifierTest):
  test_parse_verdict = test_skips = test_pass_does_not_repair = None
  test_fail_triggers_one_repair_and_gate = test_fail_without_time_does_not_repair = None

  def setUp(self):
    super().setUp()
    self.old_scan = prescan.authority_map

  def tearDown(self):
    prescan.authority_map = self.old_scan
    super().tearDown()

  def test_map_reaches_worker_verifier_and_repair(self):
    async def fake(session, timeout):
      return "PROJECT INVENTORY MAP-XYZ" if timeout >= 900 else ""
    prescan.authority_map = fake
    session = FakeSession()
    self.run_flow(session, ["worker", "VERDICT: FAIL\n1. bad", "fixed"])
    self.assertEqual(len(self.runs), 3)
    for text in self.runs:
      self.assertIn("MAP-XYZ", text)
    self.assertTrue(any(l.startswith("prescan:") for l in session.logs))

  def test_short_task_skips_prescan(self):
    called = []
    async def fake(session, timeout):
      called.append(timeout)
      return ""
    prescan.authority_map = fake
    session = FakeSession(timeout=600)
    self.run_flow(session, ["w"])
    self.assertEqual(self.runs, ["task"])
    self.assertFalse(any(l.startswith(("verifier", "prescan")) for l in session.logs))

  def test_verifier_report_logged_and_truncated(self):
    session = FakeSession()
    self.run_flow(session, ["w", "x" * 10000 + "\nVERDICT: PASS"])
    line = [l for l in session.logs if l.startswith("verifier report:")][0]
    self.assertLess(len(line), serve.REPORT_LOG_CHARS + 100)
    self.assertIn("truncated", line)
    self.assertIn("verifier verdict: PASS", session.logs)

  def test_clip(self):
    self.assertEqual(serve.clip("a\n b", 10), "a b")
    self.assertTrue(serve.clip("y" * 50, 10).endswith("[truncated, 50 chars]"))

  def test_gate_logs_checked_summary(self):
    class S:
      workdir = "/app"
      def __init__(self):
        self.logs = []
      async def write_file(self, *a):
        pass
      async def exec(self, *a):
        return {"output": '{"checked": 7, "defects": []}'}
      async def log(self, t):
        self.logs.append(t)
    s = S()
    self.assertEqual(asyncio.run(self.old[3](s, 5)), [])
    self.assertIn("checks.py: checked 7 files, 0 defects", s.logs)
    self.assertEqual(checks.gate_summary("garbage", 2), "checked ? files, 2 defects")



class LocalSession:
  """Runs tournament commands against real temp dirs instead of a container."""

  def __init__(self, tmp, out, workdir):
    self.tmp, self.out, self.workdir = tmp, out, workdir
    self.cancelled = asyncio.Event()

  async def write_file(self, path, content):
    pathlib.Path(self.tmp, pathlib.Path(path).name).write_text(content)

  async def exec(self, command, timeout=120):
    import shlex
    argv = shlex.split(command)
    argv[0], argv[1] = sys.executable, str(pathlib.Path(self.tmp, pathlib.Path(argv[1]).name))
    env = dict(os.environ, TOURNEY_TMP=self.tmp, TOURNEY_OUT=self.out)
    return {"output": subprocess.run(argv, capture_output=True, text=True, env=env).stdout}


class TournamentScriptTest(unittest.TestCase):

  def setUp(self):
    self._d = tempfile.TemporaryDirectory()
    root = pathlib.Path(self._d.name)
    self.tmp, self.out, self.work = root / "tmp", root / "output", root / "work"
    for p in (self.tmp, self.out, self.work / "in"):
      p.mkdir(parents=True)
    (self.work / "in" / "spec.pdf").write_bytes(b"%PDF-big")
    (self.work / "notes.txt").write_text("original")
    self.s = LocalSession(str(self.tmp), str(self.out), str(self.work))
    self.c1, self.c2 = str(root / "cand_1"), str(root / "cand_2")

  def tearDown(self):
    self._d.cleanup()

  def run_(self, coro):
    return asyncio.run(coro)

  def candidate(self, tag):
    (self.out / "result.xlsx").write_text("xlsx-" + tag)
    (self.work / "model.ifc").write_text("ifc-" + tag)
    (self.work / "notes.txt").write_text("edited-" + tag)
    (self.work / "newdir").mkdir(exist_ok=True)
    (self.work / "newdir" / "x.py").write_text("x=1")
    (self.tmp / "spec_suite.py").write_text("# suite " + tag)

  def inputs_intact(self):
    self.assertEqual((self.work / "in" / "spec.pdf").read_bytes(), b"%PDF-big")
    self.assertEqual((self.work / "notes.txt").read_text(), "original")

  def test_isolation_and_restore(self):
    self.assertTrue(self.run_(tournament.snapshot_baseline(self.s, str(self.work))))
    self.candidate("one")
    self.assertEqual(self.run_(tournament.archive_candidate(self.s, str(self.work), self.c1)), 4)
    # clean slate: new files gone, originals untouched or restored
    self.assertEqual(list(self.out.iterdir()), [])
    self.assertFalse((self.work / "model.ifc").exists())
    self.assertFalse((self.work / "newdir").exists())
    self.assertFalse((self.tmp / "spec_suite.py").exists())
    self.inputs_intact()
    self.candidate("two")
    self.assertEqual(self.run_(tournament.archive_candidate(self.s, str(self.work), self.c2)), 4)
    self.inputs_intact()
    # candidates are isolated from each other
    f1 = pathlib.Path(self.c1, "files").rglob("result.xlsx")
    f2 = pathlib.Path(self.c2, "files").rglob("result.xlsx")
    self.assertEqual(next(f1).read_text(), "xlsx-one")
    self.assertEqual(next(f2).read_text(), "xlsx-two")
    self.assertEqual(pathlib.Path(self.c1, "spec_suite.py").read_text(), "# suite one")
    self.assertEqual(pathlib.Path(self.c2, "spec_suite.py").read_text(), "# suite two")
    # fallback restore of candidate 1 into the empty workspace
    self.assertEqual(self.run_(tournament.safe_restore(self.s, str(self.work), self.c1)), 4)
    self.assertEqual((self.out / "result.xlsx").read_text(), "xlsx-one")
    self.assertEqual((self.work / "model.ifc").read_text(), "ifc-one")
    self.assertTrue((self.tmp / "spec_suite.py").exists())
    # a second if-empty restore must not clobber what is there now
    (self.out / "result.xlsx").write_text("judge")
    self.assertEqual(self.run_(tournament.safe_restore(self.s, str(self.work), self.c2)), 0)
    self.assertEqual((self.out / "result.xlsx").read_text(), "judge")

  def test_safe_restore_works_after_cancel_and_keeps_flag(self):
    self.run_(tournament.snapshot_baseline(self.s, str(self.work)))
    self.candidate("one")
    self.run_(tournament.archive_candidate(self.s, str(self.work), self.c1))
    self.s.cancelled.set()
    self.assertEqual(self.run_(tournament.safe_restore(self.s, str(self.work), self.c1)), 4)
    self.assertTrue(self.s.cancelled.is_set())
    self.assertTrue((self.out / "result.xlsx").exists())

  def test_failures_never_raise_and_never_delete(self):
    # archive without a baseline fails and leaves files alone
    (self.out / "keep.xlsx").write_text("k")
    self.assertEqual(self.run_(tournament.archive_candidate(self.s, str(self.work), self.c1)), -1)
    self.assertTrue((self.out / "keep.xlsx").exists())
    self.assertEqual(self.run_(tournament.restore_candidate(self.s, str(self.work), self.c1)), -1)

    class Broken:
      async def write_file(self, *a):
        raise RuntimeError("boom")
    b = Broken()
    self.assertFalse(self.run_(tournament.snapshot_baseline(b, "/app")))
    self.assertEqual(self.run_(tournament.archive_candidate(b, "/app", "/tmp/cand_1")), -1)
    self.assertEqual(self.run_(tournament.safe_restore(b, "/app", "/tmp/cand_1")), -1)
    self.assertEqual(tournament.parse_result("junk"), -1)


class TournamentFlowTest(ServeFlowTest):
  test_zero_request_crash_retries_once = test_crash_is_retried_only_once = None
  test_failure_after_requests_does_not_retry = test_cancelled_does_not_retry = None
  test_defects_trigger_one_fix_turn = test_clean_short_or_late_tasks_do_not_fix = None

  def setUp(self):
    super().setUp()
    self.calls, self.lefts, self.archive_counts = [], [], [3, 3]
    self.snapshot_ok = True
    self.safe_restore_count = 0
    self.old_t = (tournament.snapshot_baseline, tournament.archive_candidate,
                  tournament.restore_candidate, tournament.safe_restore)

    async def snap(s, w):
      self.calls.append("snapshot")
      return self.snapshot_ok

    async def archive(s, w, c):
      self.calls.append("archive " + c)
      return self.archive_counts.pop(0)

    async def restore(s, w, c, only_if_empty=False):
      self.calls.append("restore " + c)
      return 1

    async def safe(s, w, c):
      self.calls.append("safe_restore " + c)
      return self.safe_restore_count

    (tournament.snapshot_baseline, tournament.archive_candidate,
     tournament.restore_candidate, tournament.safe_restore) = snap, archive, restore, safe

    async def gate(*a):
      return []
    checks.deterministic_gate = gate
    os.environ["ENABLE_ENG_VERIFIER"] = "1"  # must still be skipped after a judge

  def tearDown(self):
    os.environ.pop("TOURNAMENT_CANDIDATES", None)
    os.environ.pop("TOURNAMENT_ADAPTIVE", None)
    os.environ["ENABLE_ENG_VERIFIER"] = "0"
    (tournament.snapshot_baseline, tournament.archive_candidate,
     tournament.restore_candidate, tournament.safe_restore) = self.old_t
    super().tearDown()

  async def fake_process(self, argv, session, on_line=None, **kw):
    out = await super().fake_process(argv, session, on_line=on_line, **kw)
    if self.lefts:
      session._left = self.lefts.pop(0)
    return out

  def flow(self, session=None, n=2, runs=6):
    os.environ["TOURNAMENT_CANDIDATES"] = str(n)
    self.codes = [(0, 1)] * runs
    self.texts = ["cand-one", "cand-two", "judge-final", "x", "y"]
    session = session or FakeSession()
    return session, asyncio.run(serve.solve(session))

  def test_default_is_v4(self):
    session, answer = self.flow(n=1)
    self.assertEqual(self.calls, [])
    self.assertEqual(len(self.runs), 2)  # worker + verifier (v4)
    self.assertNotIn("CANDIDATE 1", self.runs[0])
    self.assertFalse(any(l.startswith("tournament") for l in session.logs))

  def test_two_candidates_then_judge(self):
    session, answer = self.flow()
    self.assertEqual(len(self.runs), 3)  # no verifier after the judge
    self.assertIn("Conservative Code-First", self.runs[0])
    self.assertIn("Independent Alternative", self.runs[1])
    self.assertNotIn("CANDIDATE 2", self.runs[0])
    self.assertIn("Tournament Judge", self.runs[2])
    self.assertIn("cand-one", self.runs[2])
    self.assertIn("cand-two", self.runs[2])
    self.assertEqual(self.calls[0], "snapshot")
    self.assertEqual(self.calls[1:3], ["archive /tmp/cand_1", "archive /tmp/cand_2"])
    self.assertEqual(self.calls[-1], "safe_restore /tmp/cand_1")
    self.assertEqual(answer, "judge-final")
    for line in ("tournament: cand_1 done", "tournament: cand_2 done", "tournament: judge done"):
      self.assertIn(line, session.logs)

  def test_judge_without_files_returns_restored_candidate_summary(self):
    self.safe_restore_count = 3
    os.environ["ENABLE_ENG_VERIFIER"] = "0"
    session, answer = self.flow()
    self.assertEqual(self.calls[-1], "safe_restore /tmp/cand_1")
    self.assertEqual((answer, session.final_message), ("cand-one", "cand-one"))
    self.assertIn("tournament: judge produced no files; restored cand_1", session.logs)

  def test_short_task_skips_tournament_with_two_candidates_configured(self):
    self.assertIn('TOURNAMENT_CANDIDATES: "1"', (ROOT / "submission.yaml").read_text())
    session, _ = self.flow(FakeSession(timeout=899, left=3000))
    self.assertEqual(self.calls, [])
    self.assertEqual(self.runs, [session.instruction])
    self.assertFalse(any(l.startswith("tournament:") for l in session.logs))

  def test_full_task_with_low_time_is_single_candidate(self):
    self.flow(FakeSession(left=2300))
    self.assertEqual(self.calls, [])
    self.assertNotIn("CANDIDATE", self.runs[0])

  def test_time_runs_out_after_candidate_one(self):
    self.lefts = [1000]
    session, answer = self.flow()
    self.assertEqual(self.calls, ["snapshot"])  # nothing archived, nothing cleaned
    self.assertEqual(answer, "cand-one")
    self.assertTrue(any("single candidate" in l for l in session.logs))

  def test_snapshot_failure_falls_back_to_v4(self):
    self.snapshot_ok = False
    session, _ = self.flow()
    self.assertEqual(self.calls, ["snapshot"])
    self.assertNotIn("CANDIDATE", self.runs[0])

  def test_empty_candidate_two_restores_candidate_one(self):
    self.archive_counts = [3, 0]
    _, answer = self.flow()
    self.assertIn("restore /tmp/cand_1", self.calls)
    self.assertNotIn("Tournament Judge", "".join(self.runs))
    self.assertEqual(answer, "cand-one")

  def test_cancel_during_candidate_two_restores_candidate_one(self):
    async def archive(s, w, c):
      self.calls.append("archive " + c)
      if c.endswith("2"):
        raise serve.taskbridge.Cancelled()
      return 3
    tournament.archive_candidate = archive
    with self.assertRaises(serve.taskbridge.Cancelled):
      self.flow()
    self.assertEqual(self.calls[-1], "safe_restore /tmp/cand_1")


RATE_ERROR = ("custom rate-limited every one of 3 attempts.\n\n"
              "Provider said: HTTP 429: litellm.RateLimitError: Resource exhausted.")


class ErrorMessageTest(unittest.TestCase):

  def test_raw_failures(self):
    for text in (RATE_ERROR, "hermes exited with code 1 without a final answer.",
                 "RESOURCE_EXHAUSTED: quota", "litellm.RateLimitError: slow down",
                 "HTTP 503: unavailable", "502 Bad Gateway", '{"error": {"code": 429}}',
                 "API call failed after 3 retries: HTTP 500"):
      self.assertTrue(checks.is_error_message(text), text)

  def test_engineering_summaries_are_not_errors(self):
    for text in ("", "503 kip governs; the beam is not overloaded.",
                 "429 plf uplift. The API rate limit clause does not apply.",
                 "Error budget: 0.5% on the HTTP 500 m run.",
                 "Standard error: 0.4 mm.", "Too many requests for information remain open."):
      self.assertFalse(checks.is_error_message(text), text)

  def test_backoff_env(self):
    for raw, want in (("", [30, 60, 120]), ("1, 2,3,4", [1, 2, 3]), ("soon", [30, 60, 120])):
      with mock.patch.dict(os.environ, RATE_LIMIT_BACKOFF_SEC=raw):
        self.assertEqual(serve.backoff_delays(), want)


class RateLimitRetryTest(ServeFlowTest):
  test_zero_request_crash_retries_once = test_crash_is_retried_only_once = None
  test_failure_after_requests_does_not_retry = test_cancelled_does_not_retry = None
  test_defects_trigger_one_fix_turn = test_clean_short_or_late_tasks_do_not_fix = None

  def setUp(self):
    super().setUp()
    self.waits = []
    self.old_wait = serve.backoff_wait

    async def wait(session, seconds):
      self.waits.append(seconds)
      return True
    serve.backoff_wait = wait

  def tearDown(self):
    serve.backoff_wait = self.old_wait
    super().tearDown()

  def turns(self, texts, code=0, session=None):
    self.codes = [(code, 0)] * len(texts)
    self.texts = list(texts)
    return self.chat(session)

  def test_exponential_backoff_then_success(self):
    session = FakeSession()
    _, events = self.turns([RATE_ERROR] * 3 + ["real summary"], session=session)
    self.assertEqual(self.waits, [30, 60, 120])
    self.assertEqual(events.answer, "real summary")
    self.assertIn("rate limited; retrying in 30 s", session.logs)

  def test_at_most_three_retries_and_answer_is_kept(self):
    session = FakeSession()
    session.final_message = "good summary"
    _, events = self.turns([RATE_ERROR] * 4, code=1, session=session)
    self.assertEqual(len(self.runs), 4)
    self.assertEqual((events.answer, session.final_message), ("", "good summary"))

  def test_stderr_only_overload_is_retried(self):
    outcomes = [types.SimpleNamespace(code=1, stderr="Error 503: overloaded", stopped=False),
                types.SimpleNamespace(code=0, stderr="", stopped=False)]

    async def process(*a, **k):
      return outcomes.pop(0)
    serve.taskbridge.run_process = process
    done, _ = self.chat()
    self.assertEqual((done.code, self.waits), (0, [30]))

  def test_no_retry_without_time_or_on_clean_answer(self):
    self.turns([RATE_ERROR], session=FakeSession(left=200))
    self.turns(["The rate limit of 429 requests is documented."])
    self.assertEqual((len(self.runs), self.waits), (2, []))

  def test_cancel_ends_backoff_at_once(self):
    serve.backoff_wait = self.old_wait  # the real 30 s pause
    session = FakeSession()
    self.codes, self.texts = [(1, 0)] * 2, [RATE_ERROR] * 2

    async def go(home):
      asyncio.get_running_loop().call_later(0.05, session.cancelled.set)
      await asyncio.wait_for(serve.chat(session, Relay(), home, "q"), 5)

    with tempfile.TemporaryDirectory() as d:
      asyncio.run(go(pathlib.Path(d)))
    self.assertEqual(len(self.runs), 1)

  def test_crash_keeps_streamed_text(self):
    self.codes = [(1, 2)]
    self.assertEqual(asyncio.run(serve.solve(FakeSession(timeout=600))), "hihi")

  def test_failed_verifier_is_logged_as_failed(self):
    os.environ["ENABLE_ENG_VERIFIER"] = "1"
    self.addCleanup(os.environ.__setitem__, "ENABLE_ENG_VERIFIER", "0")

    async def gate(*a):
      return []
    checks.deterministic_gate = gate
    self.codes = [(0, 0)] * 5
    self.texts = ["worker"] + [RATE_ERROR] * 4
    session = FakeSession()
    self.assertEqual(asyncio.run(serve.solve(session)), "worker")
    self.assertTrue(any(l.startswith("verifier failed (") for l in session.logs))
    self.assertFalse(any(l.startswith("verifier verdict") for l in session.logs))

  def test_failed_review_repair_keeps_worker_answer(self):
    os.environ["ENABLE_ENG_VERIFIER"] = "1"
    self.addCleanup(os.environ.__setitem__, "ENABLE_ENG_VERIFIER", "0")

    async def gate(*a):
      return []
    checks.deterministic_gate = gate
    self.codes = [(0, 0)] * 6
    self.texts = ["worker", "VERDICT: FAIL\n1. gap"] + [RATE_ERROR] * 4
    self.assertEqual(asyncio.run(serve.solve(FakeSession())), "worker")


class AdaptiveTournamentTest(TournamentFlowTest):
  test_default_is_v4 = test_two_candidates_then_judge = None
  test_short_task_skips_tournament_with_two_candidates_configured = None
  test_full_task_with_low_time_is_single_candidate = None
  test_time_runs_out_after_candidate_one = test_snapshot_failure_falls_back_to_v4 = None
  test_empty_candidate_two_restores_candidate_one = None
  test_cancel_during_candidate_two_restores_candidate_one = None

  def run_texts(self, texts, adaptive="1", gates=()):
    patch = mock.patch.dict(os.environ, TOURNAMENT_CANDIDATES="2",
                            TOURNAMENT_ADAPTIVE=adaptive, RATE_LIMIT_BACKOFF_SEC="0,0,0")
    patch.start()
    self.addCleanup(patch.stop)
    results = list(gates)

    async def gate(*a):
      return results.pop(0) if results else []
    checks.deterministic_gate = gate
    self.codes = [(0, 0)] * len(texts)
    self.texts = list(texts)
    session = FakeSession()
    return session, asyncio.run(serve.solve(session))

  def test_triage_pass_exits_early(self):
    self.assertIn('TOURNAMENT_ADAPTIVE: "1"', (ROOT / "submission.yaml").read_text())
    session, answer = self.run_texts(["cand-one", "ok\nVERDICT: PASS"])
    self.assertEqual((len(self.runs), answer), (2, "cand-one"))
    self.assertEqual(session.final_message, "cand-one")
    self.assertEqual(self.calls, ["snapshot"])
    self.assertIn("tournament: adaptive early-exit after cand_1 (verifier PASS)", session.logs)

  def test_triage_fail_runs_candidate_two_and_judge(self):
    _, answer = self.run_texts(
        ["cand-one", "VERDICT: FAIL\n1. GAP-XYZ", "cand-two", "judge-final"])
    self.assertEqual((len(self.runs), answer), (4, "judge-final"))
    self.assertIn("Independent Alternative", self.runs[2])
    self.assertNotIn("GAP-XYZ", self.runs[2])
    self.assertIn("VERIFIER TRIAGE", self.runs[3])
    self.assertIn("GAP-XYZ", self.runs[3])

  def test_unusable_triage_never_exits_early(self):
    for review in (["no verdict"], [RATE_ERROR] * 4):
      self.runs.clear()
      self.archive_counts = [3, 3]
      _, answer = self.run_texts(["cand-one", *review, "cand-two", "judge-final"])
      self.assertEqual(answer, "judge-final")

  def test_cancel_during_candidate_two_backoff_uses_safe_restore(self):
    async def cancel(session, seconds):
      session.cancelled.set()
      return False

    with mock.patch.object(serve, "backoff_wait", cancel):
      session, answer = self.run_texts(["cand-one", RATE_ERROR], adaptive="0")
    self.assertEqual(answer, "cand-one")
    self.assertEqual(self.calls[-1], "safe_restore /tmp/cand_1")
    self.assertNotIn("restore /tmp/cand_1", self.calls)
    self.assertIn("tournament: restored cand_1; single candidate", session.logs)

  def test_judge_stopped_at_deadline_keeps_its_files(self):
    fake = serve.taskbridge.run_process

    async def process(argv, session, **kw):
      out = await fake(argv, session, **kw)
      if "Tournament Judge" in self.runs[-1]:
        out.code, out.stopped = -1, True
      return out
    serve.taskbridge.run_process = process
    self.codes = [(0, 0)] * 2 + [(0, 1)]
    os.environ.update(TOURNAMENT_CANDIDATES="2")
    self.texts = ["cand-one", "cand-two"]
    session = FakeSession()
    self.assertEqual(asyncio.run(serve.solve(session)), "hi")
    self.assertIn("tournament: judge done", session.logs)
    self.assertNotIn("archive /tmp/judge_partial", self.calls)

  def test_judge_stopped_without_files_returns_restored_candidate_summary(self):
    self.safe_restore_count = 3
    os.environ["ENABLE_ENG_VERIFIER"] = "0"
    fake = serve.taskbridge.run_process

    async def process(argv, session, **kw):
      out = await fake(argv, session, **kw)
      if "Tournament Judge" in self.runs[-1]:
        out.code, out.stopped = -1, True
      return out

    serve.taskbridge.run_process = process
    self.codes = [(0, 0)] * 2 + [(0, 1)]
    os.environ["TOURNAMENT_CANDIDATES"] = "2"
    self.texts = ["cand-one", "cand-two"]
    session = FakeSession()
    self.assertEqual(asyncio.run(serve.solve(session)), "cand-one")
    self.assertEqual(session.final_message, "cand-one")
    self.assertEqual(self.calls[-1], "safe_restore /tmp/cand_1")

  def test_format_defects_skip_triage(self):
    self.run_texts(["cand-one", "cand-two", "judge-final"], gates=[["a: bad"]])
    self.assertEqual(len(self.runs), 3)
    self.assertNotIn("Peer-Review", "".join(self.runs))

  def test_adaptive_off_is_unconditional_best_of_two(self):
    _, answer = self.run_texts(["cand-one", "cand-two", "judge-final"], adaptive="0")
    self.assertEqual((len(self.runs), answer), (3, "judge-final"))
    self.assertNotIn("VERIFIER TRIAGE", self.runs[2])

  def test_judge_failure_keeps_candidate_one_summary(self):
    os.environ["ENABLE_ENG_VERIFIER"] = "0"
    self.archive_counts = [3, 3, 1]
    session, answer = self.run_texts(
        ["cand-one", "cand-two"] + [RATE_ERROR] * 4, adaptive="0")
    self.assertEqual((answer, session.final_message), ("cand-one", "cand-one"))
    self.assertTrue(any(l.startswith("tournament: judge failed (custom rate-limited")
                        for l in session.logs))
    self.assertNotIn("tournament: judge done", session.logs)
    self.assertEqual(self.calls[-1], "restore /tmp/cand_1")

  def test_judge_failure_prefers_clean_candidate_two(self):
    os.environ["ENABLE_ENG_VERIFIER"] = "0"
    self.archive_counts = [3, 3, 1]
    _, answer = self.run_texts(
        ["cand-one", "cand-two"] + [RATE_ERROR] * 4, adaptive="0", gates=[["a: bad"], []])
    self.assertEqual(answer, "cand-two")
    self.assertEqual(self.calls[-2:], ["archive /tmp/judge_partial", "restore /tmp/cand_2"])


class JudgePromptTest(unittest.TestCase):
  def test_adaptive_safety_margin_requires_missed_bound_and_exact_formula_check(self):
    for prompt in (prompts.ENGINEERING_NOTES, prompts.candidate_strategy_note(2),
                   prompts.tournament_judge_instruction("task", "", [])):
      text = " ".join(prompt.split())
      self.assertIn("1–2% safety margin inside tight hard inequality caps", text)
      self.assertIn("Only if the buffered optimum misses a stated cost, savings or objective bound, "
                    "tighten the margin to 0.25–0.5% after verifying the exact formulas at full "
                    "precision against `/tmp/spec_suite.py`.", text)

  def test_worker_and_judge_require_self_contained_final_messages(self):
    for prompt in (prompts.ENGINEERING_NOTES, prompts.tournament_judge_instruction("task", "", [])):
      text = " ".join(prompt.split())
      for phrase in ("Make the final assistant message self-contained", "final dispositions",
                     "holds with release conditions", "key verified numbers and margins",
                     "exact deliverable paths", "exact source citations"):
        self.assertIn(phrase, text)

  def test_pareto_optimization_after_feasibility(self):
    for prompt in (prompts.ENGINEERING_NOTES, prompts.candidate_strategy_note(2),
                   prompts.tournament_judge_instruction("task", "", [])):
      for phrase in ("After G = 1", "/tmp/optimize.py", "top 5 cost/objective drivers",
                     "parametric/discrete sweep", "/tmp/spec_suite.py",
                     "100%", "cost/objective bound", "no further feasible improvement"):
        self.assertIn(phrase, prompt)

  def test_artifact_round_trip_and_optimization_guards_reach_all_roles(self):
    stages = {
        "worker": prompts.build_instruction("task", prompts.FULL_TASK_SEC),
        "verifier": prompts.verifier_instruction("task", ""),
        "judge": prompts.tournament_judge_instruction("task", "", []),
    }
    for stage, prompt in stages.items():
      with self.subTest(stage=stage):
        text = " ".join(prompt.split())
        for phrase in (
            "spatial, 3D, CAD, BIM, IFC, DXF or script-generated artifact",
            "one-object fixture at known nonzero (X, Y, Z) with known dimensions",
            "Reopen the saved fixture with an independent geometry reader",
            "ifcopenshell.geom.create_shape or ezdxf",
            "Assert tessellation succeeds and world-space coordinates and extents",
            "match intended values in target units within 1%",
            "For every run of `/tmp/spec_suite.py`, `/tmp/judge_audit.py`",
            "re-execute any generator in a clean temp directory",
            "reopen the final artifact on disk. Use file readback exclusively",
            "resolve any numeric mismatch even if it appears to stem from an API convention",
            "1–2% safety margin inside tight hard inequality caps whenever feasible",
            "Flag any sign change in a recomputed margin immediately",
            "exhaustively enumerate the full feasible combination space whenever tractable (<= 10^6 states)",
            "solve globally via MILP, branch-and-bound or dynamic programming",
        ):
          self.assertIn(phrase, text)

  def test_forensic_audit_and_hold(self):
    verifier = prompts.verifier_instruction("task", "worker summary")
    for prompt in (prompts.ENGINEERING_NOTES, verifier,
                   prompts.tournament_judge_instruction("task", "", [])):
      for phrase in ("EVERY parameter and column", "raw source tables",
                     "From / To / Cc", "who actually received",
                     "title-block", "revision-table issue date",
                     "enforce the HOLD", "never decline to hold",
                     "never approve while a hold remains"):
        self.assertIn(phrase, prompt)
    self.assertIn("use `VERDICT: FAIL` while it remains", verifier)

  def test_geometry_and_register_audit(self):
    verifier = prompts.verifier_instruction("task", "worker summary")
    for prompt in (prompts.ENGINEERING_NOTES, verifier,
                   prompts.tournament_judge_instruction("task", "", [])):
      for phrase in ("openings, cutouts, voids", "assert zero overlap",
                     "exact same element/cell array", "counteracting dead-load factors",
                     "orthogonal axis", "Requirements Register", "zero unregistered constraints"):
        self.assertIn(phrase, " ".join(prompt.split()))

  def test_model_and_design_basis_rules_reach_worker_verifier_and_judge(self):
    stages = {
        "worker": prompts.build_instruction("task", prompts.FULL_TASK_SEC),
        "verifier": prompts.verifier_instruction("task", ""),
        "judge": prompts.tournament_judge_instruction("task", "", []),
    }
    rules = {
        "internal forces": (
            "solved numerical model", "shears, moments", "boundary (including chord)",
            "collector forces, reactions and deflections from that solution", "Integrate stress or shear",
            "static equilibrium (sum of forces and moments zero for each static load case",
            "Do not substitute single-span or tributary shortcuts",
        ),
        "opposing loads": (
            "counteracting dead-load factors", "eligible superimposed dead load",
            "component self-weight in D", "`/tmp/spec_suite.py`, print the gross demand",
            "D_superimposed, D_self_weight, factor*D_total and net demand in consistent units",
            "Apply each term once with the correct sign",
        ),
        "governing case": (
            "For every component, compute dimensionless DCR = demand / capacity",
            "for every applicable limit state in every scenario, using matched demands and limits",
            "Include serviceability and operational limits",
            "governing scenario and limit state with programmatic argmax(DCR)",
            "specified tie rule or a deterministic order",
        ),
        "dependent minimum": (
            "Check each dependent item's base minimum even when no adjustment applies",
            "Recheck dependent sizes and margins after changing a primary selection",
        ),
        "basis of exceptions": (
            "In the design basis, cite each exception, state the default rule",
            "threshold or condition that triggers the exception, and quantify its effect",
        ),
    }
    for stage, prompt in stages.items():
      text = " ".join(prompt.split())
      for rule, phrases in rules.items():
        with self.subTest(stage=stage, rule=rule):
          for phrase in phrases:
            self.assertIn(phrase, text)

  def test_judge_preserves_verified_requirements_from_both_candidates(self):
    prompt = prompts.tournament_judge_instruction("task", "", [])
    text = " ".join(prompt.split())
    for phrase in (
        "When a Requirements Register or Compliance Matrix is required",
        "deduplicated UNION of verified, source-cited requirements from Candidate 1 AND Candidate 2",
        "Preserve every distinct requirement and its citations even if one candidate is selected",
        "Remove only demonstrably false or fabricated requirements and add any verified omissions",
        "Aggressively consolidate overlapping or redundant rows so every distinct "
        "hard constraint family is represented within any stated row cap",
        "verify the final register still covers the union",
    ):
      self.assertIn(phrase, text)
    self.assertLess(text.index("deduplicated UNION"), text.index("Select the superior compliant candidate"))

  def test_prescan_document_provenance(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = pathlib.Path(tmp)
      (root / "S-101_Drawing.txt").write_text(
          "TITLE BLOCK\nDrawing S-101\nRev. 2\nIssue Date: 06/18/2026\n",
          encoding="utf-8",
      )
      docx_path = root / "Spec_Memo.docx"
      with zipfile.ZipFile(docx_path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            "<w:document><w:body><w:p>Addendum 3 issued 2026-07-01</w:p></w:body></w:document>",
        )
      script = root / "_scan.py"
      script.write_text(prescan.SCAN_SCRIPT, encoding="utf-8")
      out = subprocess.check_output(
          [sys.executable, str(script), str(root), str(prescan.MAX_CHARS)],
          text=True,
      )
      self.assertIn("Document revision/date headers", out)
      self.assertIn("S-101_Drawing.txt: revs=Rev. 2 | dates=06/18/2026", out)
      self.assertIn("Spec_Memo.docx: revs=Addendum 3 | dates=2026-07-01", out)


  def test_strategy_notes_differ(self):
    one, two = prompts.candidate_strategy_note(1), prompts.candidate_strategy_note(2)
    self.assertIn("Conservative Code-First", one)
    self.assertIn("G=1", one)
    self.assertIn("Independent Alternative", two)
    self.assertIn("O'", two)
    self.assertEqual(prompts.candidate_strategy_note(3), "")

  def test_judge_instruction(self):
    cands = [{"index": 1, "dir": "/tmp/cand_1", "summary": "S1", "gate": []},
             {"index": 2, "dir": "/tmp/cand_2", "summary": "S2", "gate": ["/output/a.xlsx: is empty"]}]
    text = prompts.tournament_judge_instruction("TASKTEXT", "MAPTEXT", cands)
    for word in ("TASKTEXT", "MAPTEXT", "/tmp/cand_1", "/tmp/cand_2", "/tmp/judge_audit.py",
                 "DISAGREEMENTS", "spec_suite.py", "S1", "S2", "a.xlsx: is empty", "clean",
                 "synthesize", "verified margins"):
      self.assertIn(word, text)
    self.assertNotIn("MAPTEXT", prompts.tournament_judge_instruction("T", "", cands))
    self.assertNotIn("artifacts/", text + prompts.candidate_strategy_note(1) + tournament.TOURNEY_SCRIPT)


if __name__ == "__main__":
  unittest.main()
