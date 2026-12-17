import base64
"""Offline tests: config generation, prompts and checks. Run: python -m unittest."""

import asyncio
import io
import json
import os
import pathlib
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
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
import engineering_audit  # noqa: E402
import geometry_digest  # noqa: E402
import prescan  # noqa: E402
import register_scan  # noqa: E402
import prompts  # noqa: E402
import serve  # noqa: E402
import source_review  # noqa: E402
import tournament  # noqa: E402
import vision_mcp  # noqa: E402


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

  def test_v14_drawing_legibility_and_network_anchors(self):
    for prompt in (prompts.build_instruction("do it", 900),
                   prompts.verifier_instruction("do it", "")):
      text = " ".join(prompt.split())
      self.assertIn("re-call `mcp__viewer__view_image` with a tight `crop=[x0,y0,x1,y1]`", text)
      self.assertIn("until every critical detail is fully legible", text)
      self.assertIn("Never guess, approximate or hedge", text)
      self.assertIn("verify programmatically", text)
      self.assertIn("connects to its declared boundary/service-entry anchor and reaches all zones or units", text)

  def test_v14_solver_infeasibility_triggers_model_audit(self):
    worker = prompts.build_instruction("do it", 900)
    phase_two, phase_three = worker.split("Phase 2", 1)[1].split("Phase 3", 1)
    self.assertIn("Apply the Phase 2 infeasibility rule", phase_three)
    for prompt in (phase_two, prompts.verifier_instruction("do it", "")):
      text = " ".join(prompt.split())
      self.assertIn("no feasible solution or finds only solutions far above the cost or budget bound", text)
      self.assertIn("treat it as a bug in your engineering model", text)
      self.assertIn("raw source documents until feasibility is achieved", text)
      self.assertIn("Never accept an infeasible fallback", text)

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


class RegisterScanTest(unittest.TestCase):

  def test_saved_archive_scoped_to_document_section_and_revision(self):
    with tempfile.TemporaryDirectory() as d:
      root = pathlib.Path(d)
      index, gaps = root / "index", root / "gaps"
      for name in ("ABC-2_current.txt", "DEF-3_superseded.txt"):
        (root / name).write_text("2. Loads\nSpacing shall not exceed 12 inches.")
      (root / "library").mkdir()
      (root / "library" / "ref.txt").write_text("Must request copyright permission.")
      info = register_scan.extract(root, index)
      self.assertGreaterEqual(info["candidates"], 3)
      target = "constraint_register.csv"
      archive = root / "submission.zip"
      for section, expected in (("Sec.20", 1), ("Sec.2", 0)):
        with zipfile.ZipFile(archive, "w") as z:
          z.writestr(target, f"document,clause,requirement\nABC-2,{section},Spacing limit")
        result = register_scan.review(root, target, [str(archive)], index, gaps)
        self.assertEqual(result["possible_gaps"], expected)
        self.assertNotIn("superseded.txt", gaps.read_text())
      self.assertNotIn("possible_gaps", register_scan.review(root, "absent.csv", [str(archive)], index, gaps))

  def test_unreadable_and_truncated_are_visible(self):
    with tempfile.TemporaryDirectory() as d:
      root = pathlib.Path(d)
      (root / "bad.docx").write_bytes(b"broken")
      (root / "spec.txt").write_text("Load capacity must be stated.\n" * 40)
      index = root / "index"
      r = register_scan.extract(root, index)
      self.assertEqual(r["flagged"], 2)
      self.assertEqual(r["candidates"], register_scan.MAX_PER_SOURCE)
      self.assertIn("unreadable", index.read_text())
      self.assertIn("clause limit", index.read_text())

  def test_no_clean_result_for_unknown_schema(self):
    with tempfile.TemporaryDirectory() as d:
      root = pathlib.Path(d)
      p = root / "register.csv"
      p.write_text("foo,bar\na,b")
      result = register_scan.review(root, p.name, [str(p)])
      self.assertIn("unreadable", result["status"])

class SourceReviewTest(unittest.TestCase):
  row = {"source": "spec.pdf", "status": "governing", "scope": "north",
         "clause": "section 2", "requirement": "Minimum height",
         "value": "10 m", "evidence": "At least 10 m"}

  def test_missing_invalid_and_unresolved_sources_stay_pending(self):
    rows = [self.row, dict(self.row, source="invented.pdf"),
            dict(self.row, value=""), {"source": "spec.pdf", "status": "done"},
            {"source": "old.pdf", "status": "excluded", "reason": "replaced by spec.pdf"},
            {"source": "old.pdf", "status": "done"},
            {"source": "scan.pdf", "status": "unresolved", "reason": "illegible"},
            {"source": "scan.pdf", "status": "done"}]
    data = ("\n".join(map(json.dumps, rows)) + "\n{").encode()
    summary, text = source_review.reconcile(
        ["spec.pdf", "old.pdf", "scan.pdf", "missing.pdf"], data, True)
    self.assertEqual(summary["pending"], ["missing.pdf", "scan.pdf"])
    self.assertEqual((summary["invalid"], summary["obligations"]), (3, 1))
    self.assertNotIn("invented.pdf", text)
    self.assertIn("partial", source_review.handoff(summary))

  def test_missing_completion_and_limit_are_flagged(self):
    paths = ["spec.pdf"] + [str(i) for i in range(200)]
    summary, _ = source_review.reconcile(paths, json.dumps(self.row).encode(), False)
    self.assertTrue(summary["truncated"])
    self.assertIn("spec.pdf", summary["pending"])
    with self.assertRaises(ValueError):
      source_review.reconcile(paths, b"x" * (source_review.MAX_BYTES + 1), False)

  def test_shared_budget_accounts_for_elapsed_and_reserves_gate(self):
    session = FakeSession(left=500)
    caps = []
    clock = [0.]
    async def chat(*args, cap_sec):
      caps.append(cap_sec)
      clock[0] += 300
      return serve.taskbridge.Finished(0, ""), types.SimpleNamespace(
          raw_answer="done", answer="done", streamed="")
    async def run():
      budget = serve.RepairBudget()
      for _ in range(3):
        await budget.run(session, None, None, "repair")
      self.assertEqual(budget.left, 0)
    with mock.patch.object(serve, "chat", chat), mock.patch.object(
        serve, "time", types.SimpleNamespace(monotonic=lambda: clock[0])), mock.patch.dict(
        os.environ, REPAIR_BUDGET_SEC="550"):
      asyncio.run(run())
    self.assertEqual(caps, [320, 250])

  def test_cancelled_turn_never_starts(self):
    session = FakeSession()
    session.cancelled.set()
    with mock.patch.object(serve, "chat") as chat:
      asyncio.run(serve.RepairBudget().run(session, None, None, "repair"))
      chat.assert_not_called()


class OutputCoverageTest(unittest.TestCase):
  def test_review_cap_scales_with_uncertainty_and_reserves_repair_time(self):
    gate = checks.GateOutcome(True, {"/output/a"})
    worker = types.SimpleNamespace(answer="done")
    cap = lambda left: serve.review_cap(left, gate, worker, "task")
    self.assertEqual(cap(2000), 700)
    gate.checked_paths.add("/output/b")
    self.assertGreater(cap(2000), 700)
    multiple = cap(2000)
    gate.complete = False
    self.assertGreater(cap(2000), multiple)
    self.assertEqual(cap(610), 610 - serve.REPAIR_MIN_SEC)
    self.assertEqual(cap(float("inf")), serve.VERIFY_MAX_SEC)
    self.assertEqual(cap(20), 0)

  def test_challenge_applies_across_full_tasks_without_changing_short_tasks(self):
    for task in ("Compare alternatives", "Create a schedule", "Compute the total"):
      self.assertEqual(prompts.build_instruction(task, 30), task)
      self.assertIn("dependent outputs", prompts.build_instruction(task, prompts.FULL_TASK_SEC))
      self.assertIn(prompts.INDEPENDENT_CHECK, prompts.verifier_instruction(task, ""))
      self.assertIn(prompts.INDEPENDENT_CHECK, prompts.tournament_judge_instruction(task, "", []))

  def test_source_stage_ends_with_incremental_writes_for_both_review_types(self):
    for task in ("Verify compliance. Save as /output/report.pdf.",
                 "Submit a constraints register as /output/register.xlsx."):
      prompt = source_review.instruction(task, "INVENTORY-END")
      tail = prompt.split("INVENTORY-END")[-1]
      self.assertIn(task, prompt)
      self.assertIn(source_review.DRAFT, tail)
      self.assertIn("append its JSON lines before", tail)
      self.assertIn("read back the file", tail)

  def test_output_intent_independent_of_noun_and_format(self):
    for ext in ("md", "csv", "pdf", "docx"):
      path = f"/output/phase 2/decision.{ext}"
      task = f"Check compliance. Consolidate the results and then export the inspection log to `{path}`."
      self.assertEqual(checks.required_outputs(task), [path])
      self.assertTrue(source_review.is_record_review(task))

  def test_references_and_optional_files_are_never_required(self):
    task = ("Read the input saved as /app/in.csv. Do not write to /output/copy.csv. "
            "If requested, export to /output/optional.csv. "
            "Generate a chart using /app/sample.csv. "
            "Write the report from /app/source.csv to /output/report.md. "
            "Save as /filesystem/../secret.txt. Save as /output/./ambiguous.txt.")
    self.assertEqual(checks.required_outputs(task), ["/output/report.md"])

  def test_register_precedence_on_mixed_deliverables(self):
    task = ("Verify compliance. Submit the inspection report to /output/memo.docx. "
            "Export the compliance register to /output/log.xlsx.")
    self.assertEqual(checks.required_outputs(task), ["/output/log.xlsx", "/output/memo.docx"])
    self.assertTrue(source_review.requests_register(task))
    self.assertFalse(source_review.is_record_review(task))

  def test_memo_directives_exclude_inputs_and_negatives(self):
    for clause in ("Save the memo as", "Use the template and save the finished record as",
                   "Save it as", "Put it in a Word note saved as", "Save as"):
      task = ("Read /filesystem/attached.docx. Do not save it as /app/copy.docx. "
              f"{clause} /filesystem/final.docx please. Verify the current revision.")
      self.assertEqual(checks.required_outputs(task), ["/filesystem/final.docx"])
      self.assertTrue(source_review.requested(task))
    self.assertFalse(source_review.requested("Verify the attached /app/spec.docx."))
    self.assertFalse(source_review.requested("Save it as /app/translation.docx."))

  def test_decision_memo_handoff_does_not_invent_a_register(self):
    task = "Issue an acceptance determination. Save the memo as /filesystem/report.docx."
    note = source_review.instruction(task, "")
    self.assertIn("inherited assumption", note)
    summary, _ = source_review.reconcile(["a"], b"", False)
    handoff = source_review.handoff(summary, task)
    self.assertIn("conditional calculations", handoff)
    self.assertNotIn("packaged register", handoff)
    self.assertIn(task, prompts.fix_instruction(["missing"], task))

  def test_only_explicit_outputs(self):
    text = ("Read /app/source.pdf.\nDo not create /app/other.pdf\n"
            "Use the spec; write your deliverable to `/filesystem/project/output/submission.zip`.\n"
            "Save as /output/results.csv\nSave /app/../secret.txt")
    self.assertEqual(checks.required_outputs(text),
                     ["/filesystem/project/output/submission.zip", "/output/results.csv"])

  def test_missing_and_oversize_are_not_clean(self):
    with tempfile.TemporaryDirectory() as d:
      root = pathlib.Path(d)
      work = root / "work"
      work.mkdir()
      script = root / "gate.py"
      script.write_text(checks.GATE_SCRIPT.replace("300, 100 * 1024 * 1024", "300, 2")
                        .replace('"/output"', repr(str(work))), encoding="utf-8")
      def gate():
        return checks.parse_gate_output(subprocess.check_output(
            [sys.executable, str(script), str(work), "100", json.dumps([str(work / "target.csv")])],
            text=True, timeout=10))
      missing = gate()
      self.assertFalse(missing.complete)
      self.assertIn("required output missing", missing.defects[0])
      (work / "target.csv").write_bytes(b"123")
      self.assertFalse(gate().complete)
      (work / "target.csv").write_bytes(b"1")
      self.assertTrue(gate().complete)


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
    outcome = checks.parse_gate_output(out)
    self.assertTrue(outcome.ok)
    return outcome.defects

  def tessellation_defects(self, files):
    # Mock products share unit boxes, so clash reporting is tested separately.
    return [d for d in self.run_gate(files, geometry=True) if "AABB clashes" not in d]

  def test_valid_files_pass(self):
    self.assertEqual(self.run_gate({
        "a.xlsx": xlsx("1.5"), "b.docx": zipped(**{
            "word/document.xml": '<w:document xmlns:w="urn:w"><w:body><w:p><w:r>'
            '<w:t>Result</w:t></w:r></w:p></w:body></w:document>'}),
        "c.pdf": b"%PDF-1.7 x", "solution.py": b"x = 1" + NL,
        "model.ifc": NL.join([b"ISO-10303-21;", b"DATA;", b"END-ISO-10303-21;"]),
        "submission.zip": zipped(**{"ok.py": "y = 2"}), ".hidden.py": b"((",
    }), [])

  def test_word_body_must_have_content(self):
    def doc(body):
      return zipped(**{"word/document.xml": f"<document><body>{body}</body></document>"})
    defects = self.run_gate({"blank.docx": doc("<p><t> </t></p>"),
                             "bad.docx": doc("<p>"), "image.docx": doc("<drawing/>")})
    self.assertEqual(len(defects), 2)
    self.assertIn("body is blank", str(defects))
    self.assertIn("is malformed", str(defects))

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
    defects = self.tessellation_defects({
        "model.ifc": ifc("", "Axis:broken:0", "Body:valid:0",
                         "Axis:valid:0|Body:broken:0", "Body:empty:0",
                         "Body:nan:0", "Body:inf:0"),
        "invalid.ifc": ifc("invalid"),
    })
    self.assertEqual(len(defects), 5)
    for number in (4, 5, 6, 7):
      self.assertIn(f"model.ifc: IfcProduct #{number}: no tessellatable Body", "\n".join(defects))
    self.assertIn("invalid.ifc: IFC could not be parsed", "\n".join(defects))

  def test_ifc_unit_collapse_uses_world_space_centroids(self):
    defects = self.tessellation_defects({
        "collapsed.ifc": ifc(*(f"Body:valid:{i / 1000}" for i in range(5))),
        "spread.ifc": ifc(*(f"Body:valid:{i}" for i in range(5))),
        "tiny.ifc": ifc(*(["Body:tiny:0"] * 5)),
        "few.ifc": ifc(*(["Body:valid:0"] * 4)),
    })
    self.assertEqual(len(defects), 1)
    self.assertIn("collapsed.ifc: unit-scale or placement collapse suspected", defects[0])
    self.assertIn("centroid span of 0.004 m", defects[0])

  def test_ifc_product_cap_counts_only_body_products(self):
    defects = self.tessellation_defects({
        "model.ifc": ifc(*(["Axis:broken:0"] * 400),
                         *(f"Body:valid:{i}" for i in range(399)),
                         "Body:broken:0", "Body:broken:0"),
    })
    self.assertEqual(len(defects), 1)
    self.assertIn("#800: no tessellatable Body", defects[0])

  def test_ifc_clashes_reported_separately_from_tessellation(self):
    defects = self.run_gate({
        "clash.ifc": ifc("Body:valid:0", "Body:valid:0.5", "Body:valid:10"),
        "apart.ifc": ifc("Body:valid:0", "Body:valid:5", "Body:valid:10"),
    }, geometry=True)
    self.assertEqual(len(defects), 1)
    self.assertIn("clash.ifc: 1 candidate AABB clashes", defects[0])
    self.assertIn("1/2", defects[0])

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
    self.assertFalse(asyncio.run(checks.deterministic_gate(Broken(), 5)).ok)
    self.assertFalse(checks.parse_gate_output("garbage {bad").ok)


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
    async def checkpoint(*a):
      return 0
    self.addCleanup(setattr, tournament, "checkpoint_workspace", tournament.checkpoint_workspace)
    tournament.checkpoint_workspace = checkpoint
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
    return types.SimpleNamespace(
        code=code, stderr=getattr(self, "stderr", ""), stopped=False)

  def chat(self, session=None):
    with tempfile.TemporaryDirectory() as d:
      return asyncio.run(serve.chat(session or FakeSession(), Relay(), pathlib.Path(d), "q"))

  def test_nonzero_exit_logs_stderr_and_provider_error(self):
    self.codes = [(1, 0)]
    self.texts = ["Provider said: HTTP 400: function parameters schema is invalid"]
    self.stderr = "Traceback: boom" + chr(10) + "session_id: s1"
    session = FakeSession()
    self.chat(session)
    log = chr(10).join(session.logs)
    self.assertIn("hermes exited 1", log)
    self.assertIn("Traceback: boom", log)
    self.assertIn("HTTP 400: function parameters schema is invalid", log)

  def test_failure_log_is_bounded_and_skips_clean_exit(self):
    self.codes = [(1, 0), (1, 0)]  # a zero-event crash is retried once
    self.stderr = "x" * 9000
    session = FakeSession()
    self.chat(session)
    self.assertTrue(all(len(t) < 2200 for t in session.logs if "stderr tail" in t))
    self.codes, self.stderr = [(0, 1)], "warn"
    clean = FakeSession()
    self.chat(clean)
    self.assertFalse([t for t in clean.logs if "hermes exited" in t])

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
      return checks.GateOutcome(True, defects=results.pop(0))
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
      return checks.GateOutcome(True)
    checks.deterministic_gate = gate
    self.codes = [(0, 1)] * 5
    return asyncio.run(serve.solve(session))

  def test_source_review_handoff(self):
    session = FakeSession()
    session.instruction = "Write /output/constraint_register.xlsx"
    session.exec = mock.AsyncMock(return_value={"exit_code": 0, "output": '["spec.pdf"]'})
    session.write_file = mock.AsyncMock()
    session.read_file = mock.AsyncMock(return_value=json.dumps(SourceReviewTest.row).encode())
    with mock.patch.object(prescan, "authority_map", return_value=""), mock.patch.object(
        checks, "snapshot_stubs", return_value=True):
      answer = self.run_flow(session, ["source summary", "worker", "VERDICT: FAIL", "fixed", "VERDICT: PASS"])
    self.assertEqual(answer, "fixed")
    self.assertIn("independent source reviewer", self.runs[0])
    self.assertNotIn(source_review.LEDGER, self.runs[1])
    for text in self.runs[2:]:
      self.assertIn(source_review.LEDGER, text)
      self.assertIn("1 sources pending", text)
    copies = [call.args[1] for call in session.write_file.await_args_list
              if call.args[0] == source_review.LEDGER]
    self.assertEqual(len(copies), 1)
    self.assertIn("Minimum height", copies[0])

  def test_decision_memo_receives_scope_checks_before_work(self):
    session = FakeSession()
    session.instruction = "Make an acceptance determination. Save the memo as /filesystem/result.docx."
    session.exec = mock.AsyncMock(return_value={"exit_code": 0, "output": '["spec.pdf"]'})
    session.write_file = mock.AsyncMock()
    session.read_file = mock.AsyncMock(return_value=json.dumps(SourceReviewTest.row).encode())
    with mock.patch.object(prescan, "authority_map", return_value=""), mock.patch.object(
        checks, "snapshot_stubs", return_value=True):
      self.run_flow(session, ["source summary", "worker", "VERDICT: PASS"])
    for text in self.runs[1:]:
      self.assertIn("conditional calculations", text)
      self.assertNotIn("actual packaged register row", text)

  def test_source_review_skips_short_disabled_and_unrelated(self):
    session = FakeSession()
    session.exec = mock.AsyncMock()
    with mock.patch.dict(os.environ, ENABLE_SOURCE_REVIEW="0"):
      session.instruction = "Submit requirements register"
      self.run_flow(session, ["worker", "VERDICT: PASS"])
    self.assertNotIn(source_review.LEDGER, self.runs[0])
    self.runs.clear()
    self.run_flow(FakeSession(), ["worker", "VERDICT: PASS"])
    self.assertEqual(len(self.runs), 2)
    self.runs.clear()
    short = FakeSession(timeout=600)
    short.instruction = session.instruction
    self.run_flow(short, ["worker"])
    self.assertEqual(self.runs, [short.instruction])

  def test_missing_verdict_retries_once_and_can_repair(self):
    session = FakeSession()
    answer = self.run_flow(session, ["worker", "incomplete", "FAIL: totals differ", "fixed", "VERDICT: PASS"])
    self.assertEqual(answer, "fixed")
    self.assertEqual(len(self.runs), 5)
    self.assertIn("verifier verdict: FAIL", session.logs)

  def test_stage_deadlines_and_telemetry(self):
    original = serve.taskbridge.run_process
    deadlines = []
    async def process(*args, **kwargs):
      deadlines.append(kwargs["deadline"] - serve.time.monotonic())
      return await original(*args, **kwargs)
    session = FakeSession()
    with mock.patch.object(serve.taskbridge, "run_process", process):
      self.run_flow(session, ["worker", "VERDICT: PASS"])
    self.assertAlmostEqual(deadlines[0], 1950, delta=2)
    self.assertAlmostEqual(deadlines[1], 1050, delta=2)
    stages = [json.loads(x[6:]) for x in session.logs if x.startswith("stage ")]
    self.assertEqual([x["stage"] for x in stages], ["worker", "verifier"])

  @mock.patch.dict(os.environ, ENABLE_REGISTER_SCAN="")
  def test_register_scan_defaults_off(self):
    session = FakeSession()
    session.instruction = "Write /output/register.xlsx"
    with mock.patch.object(serve, "register_stage") as stage:
      self.run_flow(session, ["worker", "VERDICT: PASS"])
      stage.assert_not_called()

  @mock.patch.dict(os.environ, ENABLE_REGISTER_SCAN="1")
  def test_register_stage_wiring(self):
    session = FakeSession()
    session.instruction = "Write /output/constraint_register.csv"
    session.write_file = mock.AsyncMock()
    session.exec = mock.AsyncMock(return_value={
        "exit_code": 0, "output": 'warning: deprecated API\nREGISTER_RESULT '
        '{"status":"reviewed","possible_gaps":4}\nwarning: cleanup'})
    with mock.patch.object(prescan, "authority_map", return_value=""), mock.patch.object(
        checks, "snapshot_stubs", return_value=True):
      self.run_flow(session, ["worker", "VERDICT: FAIL", "repaired", "VERDICT: PASS"])
    self.assertIn("source_clauses.jsonl", self.runs[0])
    self.assertNotIn("register_gaps.jsonl", self.runs[0])
    for text in self.runs[1:]:
      self.assertIn("4 possible citation gaps", text)
    self.assertTrue(any(x.startswith("register final:") for x in session.logs))

  @mock.patch.dict(os.environ, ENABLE_REGISTER_SCAN="1")
  def test_failed_register_preflight_is_advisory(self):
    session = FakeSession()
    session.instruction = "Write /output/register.xlsx"
    session.write_file = mock.AsyncMock(side_effect=OSError())
    answer = self.run_flow(session, ["worker", "VERDICT: PASS"])
    self.assertEqual(answer, "worker")
    self.assertIn("Review source coverage manually", self.runs[0])

  def test_parse_verdict(self):
    self.assertEqual(checks.parse_verdict("x\nVERDICT: PASS"), ("PASS", ""))
    self.assertEqual(checks.parse_verdict("verdict: fail\n1. bad"), ("FAIL", "1. bad"))
    self.assertEqual(checks.parse_verdict("no verdict here"), ("UNKNOWN", ""))
    self.assertEqual(checks.parse_verdict(""), ("UNKNOWN", ""))

  def test_parse_verdict_with_defects_and_failure_summaries(self):
    for defect in ("FAIL: wrong total", "[FAIL] row C", "- FAIL: delay mismatch",
                   "* FAIL: ID mismatch", "HARD_FAIL: missing revision", "CHECK totals FAIL",
                   "- **FAIL**: inconsistent elevations"):
      with self.subTest(defect=defect):
        self.assertEqual(checks.parse_verdict(f"{defect}\nVERDICT: PASS"), ("FAIL", defect))
        self.assertEqual(checks.parse_verdict(f"VERDICT: PASS\n{defect}"), ("FAIL", defect))
    for summary in ("0 FAIL", "0 fails", "no FAILs", "no FAIL", "without FAIL",
                    "CHECK totals: 0 FAIL", "CHECK revisions had no FAIL",
                    "CHECK ordering completed without FAIL"):
      with self.subTest(summary=summary):
        self.assertEqual(checks.parse_verdict(f"{summary}\nVERDICT: PASS"), ("PASS", ""))

  def test_contradictory_pass_triggers_repair(self):
    answer = self.run_flow(
        FakeSession(), ["worker", "[FAIL] inconsistent totals\nVERDICT: PASS", "fixed", "VERDICT: PASS"])
    self.assertEqual(len(self.runs), 4)
    self.assertIn("[FAIL] inconsistent totals", self.runs[2])
    self.assertEqual(answer, "fixed")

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
        FakeSession(), ["worker", "VERDICT: FAIL\n1. beam fails", "fixed", "VERDICT: PASS"])
    self.assertEqual(len(self.runs), 4)
    self.assertIn("1. beam fails", self.runs[2])
    self.assertEqual(answer, "fixed")
    self.assertEqual(self.gates, 3)  # before repair, after repair, after independent review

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

  def test_latest_emails_survive_walk_and_output_caps(self):
    files = {f"a/{i:04}.eml": EML.format(
        d="Mon, 03 Feb 2025 09:00:00 +0000", s="Old instructions", b="hi")
             for i in range(602)}
    files["z/first.eml"] = EML.format(
        d="Wed, 05 Mar 2025 09:00:59 +0000", s="Controlling update", b="supersedes")
    files["z/last.eml"] = EML.format(
        d="Wed, 05 Mar 2025 09:00:01 +0000", s="Prior update", b="hi")
    out = self.scan(files, limit=525)
    self.assertLess(out.index("Prior update"), out.index("Controlling update"))
    self.assertIn("older emails truncated", out)
    self.assertLessEqual(len(out), 525)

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
    for word in ("MAPTEXT", "/tmp/spec_suite.py", "/tmp/verify_audit.py", "from scratch", "VERDICT: PASS"):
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
  def test_record_review_audits_without_worker_conclusions(self):
    session = FakeSession()
    session.instruction = "Verify compliance. Save the decision as /output/result.pdf."
    with mock.patch.dict(os.environ, ENABLE_SOURCE_REVIEW="0"):
      self.run_flow(session, ["WORKER-CONCLUSION", "VERDICT: FAIL\n1. Unsupported approval", "fixed", "VERDICT: PASS"])
    worker, verifier, repair, recheck = self.runs
    for text in (worker, verifier, repair):
      self.assertIn(source_review.DECISION_CHECK.strip(), text)
    self.assertNotIn("WORKER-CONCLUSION", verifier)
    self.assertIn(source_review.DECISION_AUDIT.strip(), verifier)
    self.assertNotIn(source_review.DECISION_AUDIT.strip(), repair)

  def test_ordinary_verification_keeps_worker_context(self):
    self.run_flow(FakeSession(), ["WORKER-CONTEXT", "VERDICT: PASS"])
    self.assertIn("WORKER-CONTEXT", self.runs[1])
    for text in self.runs:
      self.assertNotIn(source_review.DECISION_CHECK.strip(), text)
      self.assertNotIn(source_review.DECISION_AUDIT.strip(), text)

  test_parse_verdict = test_skips = test_pass_does_not_repair = None
  test_parse_verdict_with_defects_and_failure_summaries = None
  test_contradictory_pass_triggers_repair = None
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
    self.run_flow(session, ["worker", "VERDICT: FAIL\n1. bad", "fixed", "VERDICT: PASS"])
    self.assertEqual(len(self.runs), 4)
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
        return {"exit_code": 0, "output": '{"checked": 7, "checked_paths": ["/output/a"], "defects": []}'}
      async def log(self, t):
        self.logs.append(t)
    s = S()
    self.assertEqual(asyncio.run(self.old[3](s, 5)),
                     checks.GateOutcome(True, {"/output/a"}, [], 7, fields_complete=False))
    self.assertIn("checks.py: checked 7 files, 0 defects", s.logs)
    for status in ({"exit_code": 1}, {"timed_out": True}, {"truncated": True},
                   {"output": '{"checked": 0, "checked_paths": [], "defects": "bad"}'}):
      with self.subTest(status=status):
        result = asyncio.run(s.exec())
        with mock.patch.object(s, "exec", return_value={**result, **status}):
          self.assertFalse(asyncio.run(self.old[3](s, 5)).ok)



class LocalSession:
  """Runs tournament commands against real temp dirs instead of a container."""

  def __init__(self, tmp, out, workdir):
    self.tmp, self.out, self.workdir = tmp, out, workdir
    self.cancelled = asyncio.Event()

  async def write_file(self, path, content):
    pathlib.Path(self.tmp, pathlib.Path(path).name).write_text(content)

  async def exec(self, command, timeout=120):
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
      return checks.GateOutcome(True)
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
    self.assertEqual(len(self.runs), 3)  # worker + malformed review + one retry
    self.assertIn("verifier verdict: UNKNOWN", session.logs)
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
      return checks.GateOutcome(True)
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
      return checks.GateOutcome(True)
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
      return checks.GateOutcome(True, defects=results.pop(0) if results else [])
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
            "1–2% safety margin inside tight hard inequality caps whenever feasible",
            "Flag any sign change in a recomputed margin immediately",
            "exhaustively enumerate the full feasible combination space whenever tractable (<= 10^6 states)",
            "solve globally via MILP, branch-and-bound or dynamic programming",
        ):
          self.assertIn(phrase, text)

        if stage == "verifier":
          self.assertIn("Read final geometry from disk with an independent reader", text)
          self.assertNotIn("re-execute any generator", text)
        else:
          for phrase in ("For every run of `/tmp/spec_suite.py` or `/tmp/judge_audit.py`",
                         "re-execute any generator in a clean temp directory",
                         "reopen the final artifact on disk. Use file readback exclusively",
                         "resolve any numeric mismatch even if it appears to stem from an API convention"):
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
    self.assertIn("use `VERDICT: FAIL` while any hold remains", verifier)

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
            "component self-weight in D", "In your audit script, print the gross demand",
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


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
GIF = b"GIF89a" + b"\x00" * 32
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 32


class VisionToolTest(unittest.TestCase):

  def setUp(self):
    self.files, self.asked = {}, []
    self.patches = [
        mock.patch.object(vision_mcp, "prepare_image", self.prepare),
        mock.patch.object(vision_mcp, "ask_model", self.ask),
        mock.patch.dict(os.environ, TASK_WORKDIR="/app", VISION_NATIVE_IMAGE="0"),
    ]
    for p in self.patches:
      p.start()

  def tearDown(self):
    for p in self.patches:
      p.stop()

  def prepare(self, path, box, page):
    if path not in self.files:
      raise ValueError(f"no such file {path}")
    return self.files[path], path

  def ask(self, data, mime, question):
    self.asked.append((mime, len(data), question))
    return "ANSWER about the drawing"

  def test_magic_bytes(self):
    for data, mime in ((PNG, "image/png"), (JPEG, "image/jpeg"),
                       (GIF, "image/gif"), (WEBP, "image/webp")):
      self.assertEqual(vision_mcp.detect_mime(data), mime)
    for data in (b"RIFF\x00\x00\x00\x00WAVEfmt ", b"%PDF-1.7", b"plain text", b""):
      self.assertIsNone(vision_mcp.detect_mime(data))

  def test_image_is_described_by_the_model(self):
    for name, data, mime in (("a.png", PNG, "image/png"), ("b.jpg", JPEG, "image/jpeg"),
                             ("c.gif", GIF, "image/gif"), ("d.webp", WEBP, "image/webp")):
      self.files["/app/" + name] = data
      out = vision_mcp.view_image(name, "what is the width?")
      self.assertEqual([b["type"] for b in out], ["text"])
      self.assertIn("ANSWER about the drawing", out[0]["text"])
      self.assertIn(mime, out[0]["text"])
    self.assertEqual(self.asked[0][2], "what is the width?")
    vision_mcp.view_image("a.png")
    self.assertEqual(self.asked[-1][2], vision_mcp.DEFAULT_QUESTION)

  def test_invalid_image_and_crop(self):
    self.files["/app/drawing.png"] = b"not really an image"
    with self.assertRaisesRegex(ValueError, "unsupported image"):
      vision_mcp.view_image("drawing.png")
    for bad in ([0, 0, 2, 1], [0.5, 0.5, 0.2, 0.9], [0, 0, 1], "x"):
      with self.assertRaisesRegex(ValueError, "crop must be"):
        vision_mcp.view_image("drawing.png", crop=bad)
    self.assertEqual(self.asked, [])

  def test_missing_file_and_empty_path_never_crash(self):
    with self.assertRaisesRegex(ValueError, "path is required"):
      vision_mcp.view_image("")
    with mock.patch.object(vision_mcp, "send") as send:
      vision_mcp.call(7, {"name": "view_image", "arguments": {"path": "nope.png"}})
    result = send.call_args.args[0]["result"]
    self.assertTrue(result["isError"])
    self.assertIn("no such file", result["content"][0]["text"])

  def test_native_image_block_is_opt_in(self):
    self.files["/app/a.png"] = PNG
    with mock.patch.dict(os.environ, VISION_NATIVE_IMAGE="1"):
      out = vision_mcp.view_image("a.png")
    self.assertEqual([b["type"] for b in out], ["image", "text"])
    self.assertEqual(out[0]["mimeType"], "image/png")

  def test_stdio_protocol(self):
    reqs = "\n".join(json.dumps(m) for m in (
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "view_image", "arguments": {"path": ""}}},
    )) + "\n"
    out = subprocess.run([sys.executable, str(ROOT / "vision_mcp.py")], input=reqs,
                         capture_output=True, text=True, timeout=60).stdout
    got = {m["id"]: m for m in map(json.loads, out.splitlines())}
    self.assertEqual(got[2]["result"]["tools"][0]["name"], "view_image")
    self.assertIn("path is required", got[3]["result"]["content"][0]["text"])


class VisionPreparationTest(unittest.TestCase):

  def test_missing_task_pillow_falls_back_for_raw_image_and_pdf_page(self):
    from PIL import Image

    raw = io.BytesIO()
    with Image.new("RGB", (1000, 800), "red") as image:
      image.paste((0, 0, 255), (500, 0, 1000, 800))
      image.save(raw, "PNG")
    raw_b64 = base64.b64encode(raw.getvalue()).decode()
    original_import = __import__

    def import_on_task(name, *args, **kwargs):
      if name == "PIL":
        raise ModuleNotFoundError("No module named 'PIL'", name="PIL")
      return original_import(name, *args, **kwargs)

    stem = "/tmp/.vi-test-fallback"
    for source, page in (("/app/drawing.png", None), ("/app/drawing.pdf", 3)):
      with self.subTest(source=source):
        read_path = stem + "-page.png" if page else source
        routes = []

        def relay(route, **fields):
          routes.append(route)
          if route == "read_file":
            self.assertEqual(fields["path"], read_path)
            return {"ok": True, "content_b64": raw_b64}
          command = shlex.split(fields["command"])
          if command[0] == "rm":
            self.assertEqual(command, ["rm", "-f", stem + ".png", stem + "-page.png"])
            return {"exit_code": 0}
          self.assertEqual(command[:3], ["python3", "-c", vision_mcp.PREPARE_SCRIPT])
          output = io.StringIO()
          header = b"%PDF-" if page else b"\x89PNG\r"
          with (mock.patch("builtins.open", mock.mock_open(read_data=header)),
                mock.patch("builtins.__import__", side_effect=import_on_task),
                mock.patch("sys.argv", command[2:]),
                mock.patch("sys.stdout", output),
                mock.patch("shutil.which", return_value="/usr/bin/pdftoppm"),
                mock.patch("subprocess.run") as render,
                self.assertRaises(SystemExit) as exit_info):
            exec(command[2], {})
          self.assertEqual(exit_info.exception.code, 0)
          if page:
            render.assert_called_once_with(
                ["pdftoppm", "-f", "3", "-l", "3", "-r", "150", "-png",
                 "-singlefile", source, stem + "-page"], check=True)
          else:
            render.assert_not_called()
          return {"exit_code": 0, "output": output.getvalue()}

        with (mock.patch.object(vision_mcp.uuid, "uuid4",
                                return_value=types.SimpleNamespace(hex="test-fallback")),
              mock.patch.object(vision_mcp, "relay", side_effect=relay)):
          data, label = vision_mcp.prepare_image(source, [0.5, 0, 1, 1], page)
        self.assertEqual(routes, ["exec", "read_file", "exec"])
        self.assertEqual(label, source + (" page 3" if page else "") + " (cropped)")
        self.assertLessEqual(len(data), vision_mcp.MAX_IMAGE)
        with Image.open(io.BytesIO(data)) as image:
          self.assertEqual(image.format, "PNG")
          self.assertEqual(image.size, (1500, 2400))
          self.assertEqual(image.getpixel((0, 0)), (0, 0, 255))

  def test_container_prepares_before_any_read_file(self):
    for source, page, printed_page in (("/app/large.pdf", None, 1),
                                       ("/app/drawing.dat", 3, 3),
                                       ("/app/large.png", None, 0)):
      with self.subTest(path=source):
        routes = []
        box = [0.1, 0.2, 0.6, 0.9]
        def relay(route, **fields):
          routes.append(route)
          if route == "read_file":
            self.assertEqual(fields["path"], stem + ".png")
            return {"ok": True, "content_b64": base64.b64encode(PNG).decode()}
          command = shlex.split(fields["command"])
          if command[0] == "rm":
            return {"exit_code": 0}
          self.assertEqual(command[:3], ["python3", "-c", vision_mcp.PREPARE_SCRIPT])
          path, dest, crop, number, maxdim, maxbytes, _ = json.loads(command[3])
          self.assertEqual((path, dest, crop, number), (source, stem, box, page))
          self.assertEqual((maxdim, maxbytes), (2400, 2_000_000))
          return {"exit_code": 0, "output": f"prepared {printed_page}"}
        tag = "test-render"
        stem = f"/tmp/.vi-{tag}"
        with (mock.patch.object(vision_mcp.uuid, "uuid4", return_value=types.SimpleNamespace(hex=tag)),
              mock.patch.object(vision_mcp, "relay", side_effect=relay)):
          data, label = vision_mcp.prepare_image(source, box, page)
        self.assertEqual(data, PNG)
        self.assertIn("cropped", label)
        if printed_page:
          self.assertIn(f"page {printed_page}", label)
        self.assertEqual(routes, ["exec", "read_file", "exec"])

  def test_gateway_timeout_declared_model_and_mcp_errors(self):
    valid = b'{"choices":[{"message":{"content":"drawing details"}}]}'
    for status, payload in ((200, valid), (401, b""), (429, b""), (503, b""),
                            (200, b"not JSON"), (200, b'{"choices":[]}'),
                            (200, b'{"choices":[{"message":{"content":" "}}]}'),
                            (200, b'{"choices":[{"message":{"content":{}}}]}')):
      with self.subTest(status=status, payload=payload):
        def fetch(request, *, timeout):
          self.assertLessEqual(timeout, 240)
          self.assertEqual(json.loads(request.data)["model"], "declared")
          if status != 200:
            raise vision_mcp.urllib.error.HTTPError(request.full_url, status, "", {}, None)
          return io.BytesIO(payload)
        with (mock.patch.dict(os.environ, MODEL_NAME="declared", VISION_MODEL="ignored",
                              VISION_BASE_URL="https://gateway.test/v1"),
              mock.patch.object(vision_mcp, "prepare_image", return_value=(PNG, "drawing")),
              mock.patch.object(vision_mcp.urllib.request, "urlopen", side_effect=fetch),
              mock.patch.object(vision_mcp.time, "sleep"),
              mock.patch.object(vision_mcp, "send") as send):
          vision_mcp.call(7, {"name": "view_image", "arguments": {"path": "drawing.png"}})
        result = send.call_args.args[0]["result"]
        self.assertEqual(result["isError"], payload != valid)
        if status != 200:
          self.assertIn(f"HTTP {status}", result["content"][0]["text"])


class VisionWiringTest(unittest.TestCase):

  def test_serve_install_adds_pillow_to_viewer_python(self):
    manifest = (ROOT / "submission.yaml").read_text(encoding="utf-8")
    self.assertIn("uv pip install --python /opt/harness/venv/bin/python pillow", manifest)
    self.assertIn("serve: /opt/harness/venv/bin/python ", manifest)

  def test_vision_server_is_configured_without_the_key(self):
    cfg = serve.hermes_config(session([{"name": "tools"}]), Relay())
    entry = cfg["mcp_servers"]["viewer"]
    self.assertEqual(entry["command"], sys.executable)
    self.assertTrue(entry["args"][0].endswith("vision_mcp.py"))
    self.assertEqual(entry["env"]["VISION_BASE_URL"], "http://gateway.test/v1")
    self.assertEqual(entry["env"]["TASK_WORKDIR"], "/app")
    self.assertEqual(entry["env"]["MODEL_NAME"], os.environ["MODEL_NAME"])
    self.assertEqual(entry["env"]["VISION_API_KEY"], "${TASK_MODEL_API_KEY}")
    self.assertIn("tools", cfg["mcp_servers"])
    self.assertNotIn('"k"', json.dumps(cfg))
    self.assertIn("vision", serve.DISABLED_TOOLSETS)  # hermes's host-side toolset stays off
    # a server named like a disabled toolset would be stripped with it
    self.assertNotIn(serve.VISION_SERVER, serve.DISABLED_TOOLSETS)
    self.assertNotIn("vision", cfg["mcp_servers"])
    self.assertEqual(serve.VISION_TOOL, "mcp__viewer__view_image")
    # tool_search would hide the MCP tool behind tool_call
    self.assertEqual(cfg["tools"], {"tool_search": {"enabled": "off"}})

  def test_vision_can_be_disabled_and_never_shadows_a_task_server(self):
    with mock.patch.dict(os.environ, ENABLE_VISION_MCP="0"):
      self.assertNotIn("viewer", serve.hermes_config(session(), Relay())["mcp_servers"])
    cfg = serve.hermes_config(session([{"name": "viewer"}]), Relay())
    self.assertEqual(cfg["mcp_servers"]["viewer"]["url"], "http://127.0.0.1:1/mcp/viewer")
    self.assertIn("viewer_", cfg["mcp_servers"])

  def test_stage_turn_caps(self):
    self.assertEqual((serve.max_turns("worker"), serve.max_turns("verifier"),
                      serve.max_turns("repair")), (220, 50, 120))
    with mock.patch.dict(os.environ, MAX_TURNS_WORKER="50", MAX_TURNS_VERIFIER="x"):
      self.assertEqual(serve.max_turns("worker"), 50)
      self.assertEqual(serve.max_turns("verifier"), 50)
    self.assertEqual(serve.hermes_config(session(), Relay())["agent"]["max_turns"], 220)
    self.assertEqual(serve.hermes_config(session(), Relay(), 30)["agent"]["max_turns"], 30)

  def test_prepare_home_writes_the_stage_cap(self):
    for stage, cap in (("worker", 220), ("verifier", 50), ("repair", 120)):
      with tempfile.TemporaryDirectory() as d:
        home = pathlib.Path(d) / "h"
        serve.prepare_home(home, session(), Relay(), stage)
        cfg = json.loads((home / "config.yaml").read_text())
        self.assertEqual(cfg["agent"]["max_turns"], cap)


class StubDetectionTest(GateTest):
  test_valid_files_pass = test_broken_files_are_reported = None
  test_ifc_body_tessellation_defects = test_ifc_unit_collapse_uses_world_space_centroids = None
  test_ifc_product_cap_counts_only_body_products = test_ifc_timeout_preserves_fast_defects = None
  test_gate_never_raises = None

  STUB = b'"""Implement me."""\n\ndef solve(x):\n    raise NotImplementedError\n'

  def gate_with(self, files, shipped):
    with tempfile.TemporaryDirectory() as d:
      manifest = pathlib.Path(d) / "manifest.json"
      if shipped is not None:
        manifest.write_text(json.dumps(shipped))
      text = checks.GATE_SCRIPT.replace('"/tmp/_stub_manifest.json"', repr(str(manifest)))
      return self.run_gate_at(files, text)

  def run_gate_at(self, files, text):
    # files are placed under a workdir whose path the manifest keys must match
    with tempfile.TemporaryDirectory() as d:
      root = pathlib.Path(d)
      work = root / "work"
      work.mkdir()
      for name, data in files.items():
        (work / name).write_bytes(data)
      text = text.replace("shipped = {}", "shipped = {}")
      script = root / "gate.py"
      script.write_text(text, encoding="utf-8")
      import hashlib
      manifest = text.split("STUB_MANIFEST = ", 1)[1].split("\n", 1)[0]
      path = pathlib.Path(eval(manifest))
      if path.exists():
        raw = json.loads(path.read_text())
        path.write_text(json.dumps({str(work / k): v for k, v in raw.items()}))
      out = subprocess.run([sys.executable, str(script), str(work), "3600"],
                           capture_output=True, text=True, check=True, timeout=60).stdout
    outcome = checks.parse_gate_output(out)
    self.assertTrue(outcome.ok)
    return outcome.defects

  @staticmethod
  def entry(data):
    import hashlib
    return [hashlib.sha256(data).hexdigest(), len(data)]

  def test_byte_identical_stub_is_a_defect(self):
    out = self.gate_with({"solution.py": self.STUB}, {"solution.py": self.entry(self.STUB)})
    self.assertTrue(any("byte-identical" in d and "solution.py" in d for d in out), out)

  def test_edited_stub_that_still_only_raises_is_a_defect(self):
    edited = self.STUB + b"# touched\n"
    out = self.gate_with({"solution.py": edited}, {"solution.py": self.entry(self.STUB)})
    self.assertEqual(len(out), 1)
    self.assertIn("NotImplementedError/SystemExit", out[0])
    exit_only = b"import sys\n\ndef main():\n    sys.exit(1)\n"
    self.assertEqual(len(self.gate_with({"solution.py": exit_only}, None)), 1)

  def test_real_implementation_passes(self):
    real = b"def solve(x):\n    if x < 0:\n        raise NotImplementedError\n    return x * 2\n"
    self.assertEqual(self.gate_with({"solution.py": real}, {"solution.py": self.entry(self.STUB)}), [])
    guard = b"def helper():\n    raise NotImplementedError\n\nresult = helper if False else 3\nprint(result)\n"
    self.assertEqual(self.gate_with({"solution.py": guard}, None), [])

  def test_other_unchanged_python_files_are_not_deliverables(self):
    tool = b"def f():\n    raise NotImplementedError\n"
    out = self.gate_with({"helper.py": tool}, {"helper.py": self.entry(tool)})
    self.assertEqual(out, [])

  def test_snapshot_script_records_py_hashes_once(self):
    with tempfile.TemporaryDirectory() as d:
      root = pathlib.Path(d)
      (root / "w" / "sub").mkdir(parents=True)
      (root / "w" / "solution.py").write_bytes(self.STUB)
      (root / "w" / "sub" / "t.py").write_bytes(b"x=1\n")
      (root / "w" / "data.csv").write_bytes(b"a,b\n")
      script, manifest = root / "snap.py", root / "m.json"
      script.write_text(checks.STUB_SCRIPT)
      run = lambda: subprocess.run([sys.executable, str(script), str(manifest), str(root / "w")],
                                   check=True, timeout=60)
      run()
      got = json.loads(manifest.read_text())
      self.assertEqual(sorted(pathlib.Path(k).name for k in got), ["solution.py", "t.py"])
      self.assertEqual(got[str(root / "w" / "solution.py")], self.entry(self.STUB))
      (root / "w" / "solution.py").write_bytes(b"def solve(x):\n    return 1\n")
      run()  # a later call must not overwrite the task-start snapshot
      self.assertEqual(json.loads(manifest.read_text()), got)

  def test_snapshot_never_raises(self):
    class Bad:
      workdir = "/app"
      async def write_file(self, *a):
        raise RuntimeError("down")
    self.assertFalse(asyncio.run(checks.snapshot_stubs(Bad())))
    self.assertFalse(asyncio.run(checks.snapshot_stubs(types.SimpleNamespace(workdir="/"))))


class CheckpointRollbackTest(TournamentScriptTest):
  test_isolation_and_restore = test_safe_restore_works_after_cancel_and_keeps_flag = None
  test_failures_never_raise_and_never_delete = None

  def test_rollback_restores_files_and_removes_new_ones(self):
    (self.out / "result.xlsx").write_text("good")
    (self.work / "solution.py").write_text("v1")
    (self.tmp / "spec_suite.py").write_text("# suite v1")
    required = {str(self.work / "notes.txt")}
    self.assertGreaterEqual(
        self.run_(tournament.checkpoint_workspace(self.s, str(self.work), required)), 3,
    )
    (self.out / "result.xlsx").write_text("BROKEN")
    (self.work / "solution.py").unlink()
    (self.out / "extra.bin").write_text("new")
    (self.tmp / "spec_suite.py").write_text("# suite v2")
    self.assertGreaterEqual(self.run_(tournament.rollback_workspace(self.s, str(self.work))), 3)
    self.assertEqual((self.out / "result.xlsx").read_text(), "good")
    self.assertEqual((self.work / "solution.py").read_text(), "v1")
    self.assertFalse((self.out / "extra.bin").exists())
    self.assertEqual((self.tmp / "spec_suite.py").read_text(), "# suite v1")
    self.inputs_intact()

  def test_checkpoint_is_non_destructive_and_failures_return_minus_one(self):
    (self.out / "r.txt").write_text("keep")
    self.run_(tournament.checkpoint_workspace(self.s, str(self.work)))
    self.assertEqual((self.out / "r.txt").read_text(), "keep")
    self.inputs_intact()
    self.assertEqual(self.run_(tournament.checkpoint_workspace(types.SimpleNamespace(), "/w")), -1)
    self.assertEqual(self.run_(tournament.rollback_workspace(types.SimpleNamespace(), "/w")), -1)

  def test_rollback_after_cancel_keeps_the_flag(self):
    self.run_(tournament.checkpoint_workspace(self.s, str(self.work)))
    self.s.cancelled.set()
    self.assertGreaterEqual(self.run_(tournament.rollback_workspace(self.s, str(self.work))), 0)
    self.assertTrue(self.s.cancelled.is_set())


class GuardedRepairTest(ServeFlowTest):
  test_zero_request_crash_retries_once = test_crash_is_retried_only_once = None
  test_failure_after_requests_does_not_retry = test_cancelled_does_not_retry = None
  test_defects_trigger_one_fix_turn = test_clean_short_or_late_tasks_do_not_fix = None

  def setUp(self):
    super().setUp()
    self.calls = []
    self.old_t = (tournament.checkpoint_workspace, tournament.rollback_workspace)
    async def save(*a):
      self.calls.append("save")
      return 4
    async def undo(*a):
      self.calls.append("rollback")
      return 4
    tournament.checkpoint_workspace, tournament.rollback_workspace = save, undo

  def tearDown(self):
    tournament.checkpoint_workspace, tournament.rollback_workspace = self.old_t
    super().tearDown()

  def run_solve(self, session, gates):
    gates = list(gates)
    async def gate(*a):
      result = gates.pop(0) if gates else []
      return result if isinstance(result, checks.GateOutcome) else checks.GateOutcome(True, defects=result)
    checks.deterministic_gate = gate
    self.codes = [(0, 1)] * 5
    self.texts = ["worker", "repaired"]
    with tempfile.TemporaryDirectory():
      return asyncio.run(serve.solve(session))

  def test_stopped_repair_with_answer_rolls_back(self):
    async def process(*args, **kw):
      result = await self.fake_process(*args, **kw)
      result.stopped = len(self.runs) == 2
      return result
    with mock.patch.object(serve.taskbridge, "run_process", process):
      answer = self.run_solve(FakeSession(), [["broken"], []])
    self.assertEqual(answer, "worker")
    self.assertEqual(self.calls, ["save", "rollback"])

  def test_repair_launch_error_keeps_worker_and_rolls_back(self):
    async def process(*args, **kw):
      if self.runs:
        raise OSError("repair launch failed")
      return await self.fake_process(*args, **kw)
    with mock.patch.object(serve.taskbridge, "run_process", process):
      answer = self.run_solve(FakeSession(), [["broken"]])
    self.assertEqual(answer, "worker")
    self.assertEqual(self.calls, ["save", "rollback"])

  def test_all_repair_stages_share_one_budget(self):
    session = FakeSession()
    now, caps = [100.], []
    async def process(*args, **kw):
      if pathlib.Path(kw["cwd"]).name in ("fix", "repair", "recheck"):
        caps.append(kw["deadline"] - now[0])
        now[0] += 120
      return await self.fake_process(*args, **kw)
    self.codes = [(0, 1)] * 6
    self.texts = ["worker", "format", "VERDICT: FAIL", "corrected", "clean", "VERDICT: PASS"]
    checks.deterministic_gate = mock.AsyncMock(side_effect=[
        checks.GateOutcome(True, defects=["bad"]) for _ in range(3)
    ] + [checks.GateOutcome(True)] * 2)
    with mock.patch.dict(os.environ, ENABLE_ENG_VERIFIER="1", REPAIR_BUDGET_SEC="600"), \
         mock.patch.object(serve.taskbridge, "run_process", process), \
         mock.patch.object(serve, "time", types.SimpleNamespace(monotonic=lambda: now[0])):
      self.assertEqual(asyncio.run(serve.solve(session)), "corrected")
    self.assertEqual(caps, [600, 360, 240, 120])

  def test_nonzero_review_repair_with_answer_rolls_back(self):
    with mock.patch.dict(os.environ, ENABLE_ENG_VERIFIER="1"):
      self.codes = [(0, 1), (0, 1), (1, 1)]
      self.texts = ["worker", "VERDICT: FAIL", "claimed fixed"]
      checks.deterministic_gate = mock.AsyncMock(return_value=checks.GateOutcome(True))
      self.assertEqual(asyncio.run(serve.solve(FakeSession())), "worker")
    self.assertEqual(self.calls, ["save", "rollback"])

  def run_recheck(self, verdict, final=None, code=0):
    session = FakeSession()
    gate = checks.GateOutcome(True, {"/output/result.txt"})
    checks.deterministic_gate = mock.AsyncMock(side_effect=[gate, gate, final or gate])
    self.codes = [(0, 1)] * 3 + [(code, 1)]
    self.texts = ["WORKER-CLAIM", "VERDICT: FAIL\nwrong sign", "REPAIR-CLAIM", verdict]
    with mock.patch.dict(os.environ, ENABLE_ENG_VERIFIER="1"):
      return asyncio.run(serve.solve(session))

  def test_file_review_and_recheck_hide_proposed_conclusions(self):
    self.assertEqual(self.run_recheck("VERDICT: PASS\nsign verified"), "REPAIR-CLAIM")
    self.assertNotIn("WORKER-CLAIM", self.runs[1])
    self.assertNotIn("REPAIR-CLAIM", self.runs[3])
    self.assertIn("wrong sign", self.runs[3])
    self.assertEqual(self.calls, ["save"])

  def test_recheck_rejects_unresolved_or_failed_review(self):
    for verdict, code in (("VERDICT: FAIL", 0), ("uncertain", 0),
                          ("VERDICT: PASS", 1), ("FAIL: regression\nVERDICT: PASS", 0)):
      with self.subTest(verdict=verdict, code=code):
        self.calls.clear()
        self.assertEqual(self.run_recheck(verdict, code=code), "WORKER-CLAIM")
        self.assertEqual(self.calls, ["save", "rollback"])

  def test_recheck_pass_cannot_override_final_gate(self):
    for final in (checks.GateOutcome(), checks.GateOutcome(True),
                  checks.GateOutcome(True, {"/output/result.txt"}, ["broken"])):
      self.calls.clear()
      self.assertEqual(self.run_recheck("VERDICT: PASS", final), "WORKER-CLAIM")
      self.assertEqual(self.calls, ["save", "rollback"])

  def test_failed_checkpoint_skips_repair(self):
    with mock.patch.object(tournament, "checkpoint_workspace", return_value=-1):
      self.run_solve(FakeSession(), [["a: bad"]])
    self.assertEqual(len(self.runs), 1)

  def test_replacing_or_hiding_a_defect_rolls_back(self):
    for after in (checks.GateOutcome(True, defects=["b.xlsx: corrupt"]),
                  checks.GateOutcome(True, complete=False)):
      self.calls.clear()
      self.run_solve(FakeSession(), [["a.xlsx: formula error"], after])
      self.assertEqual(self.calls, ["save", "rollback"])

  def test_worse_repair_is_rolled_back(self):
    s = FakeSession()
    self.run_solve(s, [["a: bad"], ["a: bad", "b: new"]])
    self.assertEqual(self.calls, ["save", "rollback"])
    self.assertTrue(any("rolled back" in line for line in s.logs))

  def test_soft_register_advisories_do_not_roll_back_real_fix(self):
    adv = [f"[advisory] register: no filename citation found for f{i}.pdf" for i in range(13)]
    s = FakeSession()
    self.run_solve(s, [["a: wrong anchorage force"], checks.GateOutcome(True, defects=adv)])
    self.assertEqual(self.calls, ["save"])
    self.assertFalse(any("rolled back" in line for line in s.logs))

  def test_hard_defect_increase_still_rolls_back_despite_advisories(self):
    adv = ["[advisory] register: no filename citation found for x.pdf"]
    self.run_solve(FakeSession(), [["a: bad"], ["a: bad", "b: IFC clash"] + adv])
    self.assertEqual(self.calls, ["save", "rollback"])

  def test_advisories_alone_do_not_trigger_repair_and_deleted_file_still_rejected(self):
    adv = ["[advisory] register: no filename citation found for x.pdf"]
    self.run_solve(FakeSession(), [checks.GateOutcome(True, {"/output/a"}, adv)])
    self.assertEqual(self.calls, [])
    before = checks.GateOutcome(True, {"/output/a"}, ["a: bad"] + adv)
    self.calls.clear()
    self.run_solve(FakeSession(), [before, checks.GateOutcome(True, set(), adv)])
    self.assertEqual(self.calls, ["save", "rollback"])

  def test_deleted_deliverable_or_failed_gate_rolls_back(self):
    before = checks.GateOutcome(True, {"/output/file"}, ["bad"])
    for after in (checks.GateOutcome(True), checks.GateOutcome()):
      with self.subTest(after=after):
        self.calls.clear()
        self.run_solve(FakeSession(), [before, after])
        self.assertEqual(self.calls, ["save", "rollback"])

  def test_review_repair_rolls_back_when_deliverable_is_deleted(self):
    with mock.patch.dict(os.environ, ENABLE_ENG_VERIFIER="1"):
      self.texts = ["worker", "VERDICT: FAIL\nMissing detail", "repaired"]
      self.codes = [(0, 1)] * 3
      checks.deterministic_gate = mock.AsyncMock(side_effect=[
          checks.GateOutcome(True, {"/output/file"}), checks.GateOutcome(True),
      ])
      self.assertEqual(asyncio.run(serve.solve(FakeSession())), "worker")
    self.assertEqual(self.calls, ["save", "rollback"])

  def test_format_repair_requires_progress(self):
    self.run_solve(FakeSession(), [["a: bad"], []])
    self.assertEqual(self.calls, ["save"])
    self.calls.clear()
    self.runs.clear()
    self.run_solve(FakeSession(), [["a: bad"], ["a: bad"]])
    self.assertEqual(self.calls, ["save", "rollback"])

  def test_clean_deliverables_take_no_snapshot(self):
    self.run_solve(FakeSession(), [[]])
    self.assertEqual(self.calls, [])

  def test_repair_runs_with_the_repair_turn_cap(self):
    caps = []
    real = serve.prepare_home
    def spy(home, session, relay, stage="worker"):
      caps.append(stage)
      return real(home, session, relay, stage)
    serve.prepare_home = spy
    try:
      self.run_solve(FakeSession(), [["a: bad"], []])
    finally:
      serve.prepare_home = real
    self.assertEqual(caps, ["worker", "repair"])

  def test_stub_snapshot_runs_once_on_full_tasks_only(self):
    seen = []
    real = checks.snapshot_stubs
    async def spy(session):
      seen.append(1)
      return True
    checks.snapshot_stubs = spy
    try:
      self.run_solve(FakeSession(), [[]])
      self.run_solve(FakeSession(timeout=600), [])
    finally:
      checks.snapshot_stubs = real
    self.assertEqual(seen, [1])


class PromptsV12Test(unittest.TestCase):

  def roles(self):
    return {
        "worker": prompts.build_instruction("t", prompts.FULL_TASK_SEC),
        "verifier": prompts.verifier_instruction("t", "s"),
        "repair": prompts.repair_from_review_instruction("t", "r"),
        "judge": prompts.tournament_judge_instruction("t", "", []),
    }

  def test_view_image_note(self):
    for role in ("worker", "verifier", "judge"):
      text = self.roles()[role]
      self.assertIn("view_image", text, role)
      self.assertIn(f"`{serve.VISION_TOOL}`", text, role)
      normalized = " ".join(text.split())
      for phrase in ("visually inspect engineering drawings", "plan sheets", "title blocks",
                     "revision clouds", "redline bubbles and schematics",
                     "even when PDF text is extractable", "`pdftotext` misses",
                     "coordinate origin, axes and scale", "at least two independent sheets or drawings",
                     "before generating geometry", "PIL or numpy"):
        self.assertIn(phrase, normalized, role)
    self.assertNotIn("view_image", prompts.build_instruction("t", 600))

  def test_verifier_requires_independent_audit(self):
    text = " ".join(self.roles()["verifier"].split())
    for phrase in (
        "Never use the worker's generator or `/tmp/spec_suite.py` as proof of correctness",
        "fresh independent `/tmp/verify_audit.py` from scratch",
        "raw sources (emails, specs, spreadsheets, drawings) and final deliverable files",
        "Every hard constraint and gate", "Cross-file IDs, sheet and document ordering",
        "revision counts and totals", "Prose-vs-table numeric consistency",
        "every cost, delay or schedule day, penalty, count and elevation",
        "nonzero cost or delay reported as zero", "your own crops and questions",
        "Any unresolved `FAIL` line from an independent check requires `VERDICT: FAIL`",
    ):
      self.assertIn(phrase, text)

  def test_spatial_rules_reach_every_role(self):
    for role, text in self.roles().items():
      self.assertIn(prompts.SPATIAL_CHECKS, text, role)
      if role == "verifier":
        self.assertNotIn("end-to-end skeleton", text)
      else:
        self.assertIn(prompts.SPATIAL_RULES, text, role)

  def test_register_rules_reach_every_role(self):
    for role, text in self.roles().items():
      self.assertIn(prompts.REGISTER_CHECKS, text, role)

  def test_explicit_scope_statements_reach_every_role(self):
    for role, text in self.roles().items():
      self.assertIn(prompts.SCOPE_STATEMENTS, text, role)
    for phrase in ("unaffected items/ratings", "records/IDs absent from project files",
                   "data not used", "solely holds approval/certification authority"):
      self.assertIn(phrase, prompts.SCOPE_STATEMENTS)
    for banned in ("artifacts/", "artifacts" + chr(92), "dev grader", "dev-grader", "dev_grader", "hydrogen"):
      self.assertNotIn(banned, prompts.SCOPE_STATEMENTS.lower())

  def test_entity_gate_and_consistency_reach_every_role(self):
    for role, text in self.roles().items():
      self.assertIn(prompts.FINAL_CONSISTENCY, text, role)
    for phrase in ("Before packaging", "every distinct entity/plant/zone/circuit",
                   "individually passes all hard constraints", "one passing entity never implies all pass",
                   "every elevation, revision number, status and closing-section recommendation",
                   "across the entire deliverable for self-contradiction"):
      self.assertIn(phrase, prompts.FINAL_CONSISTENCY)
    for banned in ("artifacts/", "artifacts" + chr(92), "dev grader", "dev-grader", "dev_grader", "hydrogen"):
      self.assertNotIn(banned, prompts.FINAL_CONSISTENCY.lower())

  def test_new_clauses_have_no_banned_references(self):
    text = "\n".join(self.roles().values()) + vision_mcp.GUIDE + vision_mcp.TOOLS[0]["description"]
    for word in ("artifacts/", "dev grader", "dev-grader", "dev_grader", "hydrogen"):
      self.assertNotIn(word, text.lower())
    self.assertNotRegex(text, r"\b[A-Z]\d{2}\b")


class V27GateTest(unittest.TestCase):

  def write(self, root, name, text):
    path = pathlib.Path(root) / name
    path.write_text(text, encoding="utf-8")
    return path

  def test_geometry_digest_readers(self):
    with tempfile.TemporaryDirectory() as d:
      csv_path = self.write(d, "pts.csv", "X,Y,Z\n0,0,0\n10,20,30\n")
      limits = {}
      self.assertIn("2 rows", geometry_digest.geometry_summary(str(csv_path), limits))
      self.assertEqual(limits, {"x": [0.0, 10.0], "y": [0.0, 20.0], "z": [0.0, 30.0]})
      ply = self.write(d, "m.ply", "ply\nformat ascii 1.0\nelement vertex 2\nproperty float x\n"
                       "property float y\nproperty float z\nend_header\n0 0 0\n1 2 3\n")
      self.assertIn("bounds=", geometry_digest.geometry_summary(str(ply)))
      dxf = self.write(d, "a.dxf", "0\nSECTION\n2\nENTITIES\n0\nLINE\n8\nWALL\n0\nENDSEC\n")
      self.assertIn("('WALL', 'LINE')", geometry_digest.geometry_summary(str(dxf)))
      ifc_path = self.write(d, "a.ifc", "#1=IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.);\n"
                            "#2=IFCUNITASSIGNMENT((#1));\n")
      self.assertIn("MILLI", geometry_digest.geometry_summary(str(ifc_path)))
      self.assertEqual(geometry_digest.geometry_summary("x.txt"), "")

  def test_prescan_embeds_geometry_digest(self):
    self.assertIn("def geometry_summary", prescan.SCAN_SCRIPT)
    self.assertIn("Geometry digest", prescan.SCAN_SCRIPT)

  def test_spatial_pairs_and_scale_warning(self):
    boxes = [("1", (0, 0, 0), (1, 1, 1)), ("2", (1, 1, 1), (2, 2, 2)), ("3", (5, 5, 5), (6, 6, 6))]
    self.assertEqual(engineering_audit.spatial_pairs(boxes), (1, ["1/2"]))
    limits = {"x": [0, 1000], "y": [0, 2000]}
    self.assertTrue(engineering_audit.scale_warning((0, 0, 0), (1, 2, 0), limits))
    self.assertFalse(engineering_audit.scale_warning((0, 0, 0), (1000, 2000, 0), limits))

  def test_summary_row_must_match_table(self):
    with tempfile.TemporaryDirectory() as d:
      good = self.write(d, "good.json", json.dumps({"items": [{"load": 1}, {"load": 2}], "total": 3}))
      bad = self.write(d, "bad.json", json.dumps({"items": [{"load": 1}, {"load": 2}], "total": 5}))
      self.assertEqual(engineering_audit.engineering_audit([good], d), [])
      findings = engineering_audit.engineering_audit([bad], d)
      self.assertEqual(len(findings), 1)
      self.assertIn("expected 3", findings[0])

  def test_register_closure_requires_filename_citation(self):
    with tempfile.TemporaryDirectory() as d:
      self.write(d, "drawing.dxf", "0\nEOF\n")
      self.write(d, "old_superseded.pdf", "x")
      register = self.write(d, "compliance_register.csv", "requirement,source\nr1,other.txt\n")
      findings = engineering_audit.engineering_audit([register], d)
      self.assertEqual(findings, ["[advisory] register: no filename citation found for drawing.dxf"])
      register.write_text("requirement,source\nr1,drawing.dxf\n", encoding="utf-8")
      self.assertEqual(engineering_audit.engineering_audit([register], d), [])

  def test_register_closure_skips_archive_and_library_dirs(self):
    with tempfile.TemporaryDirectory() as d:
      for sub in ("90_archive", "library", "reference_codes"):
        (Path(d) / sub).mkdir()
        (Path(d) / sub / "old.dxf").write_text("0\nEOF\n", encoding="utf-8")
      (Path(d) / "active").mkdir()
      (Path(d) / "active" / "plan.ifc").write_text("x", encoding="utf-8")
      register = self.write(d, "compliance_register.csv", "requirement,source\nr1,other.txt\n")
      self.assertEqual(engineering_audit.engineering_audit([register], d),
                       ["[advisory] register: no filename citation found for plan.ifc"])

  def test_total_row_sums_only_items_above_it(self):
    with tempfile.TemporaryDirectory() as d:
      rows = [{"item": "a", "kips": 1}, {"item": "b", "kips": 2}, {"item": "total", "kips": 3},
              {"item": "derived", "kips": 100}]
      good = self.write(d, "good.json", json.dumps({"rows": rows}))
      self.assertEqual(engineering_audit.engineering_audit([good], d), [])
      rows[2]["kips"] = 9
      bad = self.write(d, "bad.json", json.dumps({"rows": rows}))
      self.assertEqual(len(engineering_audit.engineering_audit([bad], d)), 1)

  def test_register_citation_ignores_punctuation_and_case(self):
    with tempfile.TemporaryDirectory() as d:
      self.write(d, "UFC_3-501-01_2024.pdf", "x")
      register = self.write(d, "compliance_register.csv", "requirement,source\nr1,UFC 3-501-01 2024\n")
      self.assertEqual(engineering_audit.engineering_audit([register], d), [])

  def test_zipped_deliverables_are_audited(self):
    with tempfile.TemporaryDirectory() as d:
      bad = json.dumps({"items": [{"load": 1}, {"load": 2}], "total": 5})
      archive = Path(d) / "submission.zip"
      archive.write_bytes(zipped(**{"calc.json": bad, "nested.zip": zipped(**{"inner.json": bad})}))
      findings = engineering_audit.engineering_audit([archive], d)
      self.assertEqual(len(findings), 2)
      self.assertTrue(all("expected 3" in f for f in findings))
      self.assertIn(str(Path("submission.zip") / "calc.json"), findings[0])
      good = Path(d) / "good.zip"
      good.write_bytes(zipped(**{"calc.json": bad.replace("5", "3")}))
      self.assertEqual(engineering_audit.engineering_audit([good], d), [])
      junk = Path(d) / "junk.zip"
      junk.write_bytes(b"not a zip")
      self.assertEqual(engineering_audit.engineering_audit([junk], d), [])

  def test_zipped_register_closure_scans_external_input_dir(self):
    with tempfile.TemporaryDirectory() as d:
      root = Path(d) / "inputs"
      (root / "project" / "archive").mkdir(parents=True)
      (root / "output").mkdir()
      (root / "project" / "plan.dxf").write_text("0\nEOF\n")
      (root / "project" / "survey.csv").write_text("x\n1\n")
      (root / "project" / "archive" / "plan_REV1_SUPERSEDED.dxf").write_text("0\nEOF\n")
      (root / "output" / "stale.pdf").write_text("x")
      (root / "project" / "template.dxf").write_text("0\nEOF\n")
      archive = root / "output" / "submission.zip"
      archive.write_bytes(zipped(**{
          "compliance_register.csv": "requirement,source\nr1,plan.dxf\n", "template.dxf": "0\nEOF\n"}))
      self.assertEqual(engineering_audit.engineering_audit([archive], root),
                       ["[advisory] register: no filename citation found for survey.csv"])
      archive.write_bytes(zipped(**{"compliance_register.csv": "requirement,source\nr1,plan.dxf survey\n"}))
      self.assertEqual(engineering_audit.engineering_audit([archive], root),
                       ["[advisory] register: no filename citation found for template.dxf"])
      archive.write_bytes(zipped(**{"notes.md": "# memo\n"}))
      self.assertEqual(engineering_audit.engineering_audit([archive], root), [])

  def test_zipped_workbook_is_audited(self):
    try:
      import openpyxl
    except ImportError:
      self.skipTest("openpyxl unavailable")
    with tempfile.TemporaryDirectory() as d:
      book = openpyxl.Workbook()
      sheet = book.active
      sheet.append(["Percent loss", 0.5, 20])
      buffer = io.BytesIO()
      book.save(buffer)
      archive = Path(d) / "submission.zip"
      archive.write_bytes(zipped(**{"calc.xlsx": buffer.getvalue()}))
      findings = engineering_audit.engineering_audit([archive], d)
      self.assertEqual(len(findings), 1)
      self.assertIn(str(Path("submission.zip") / "calc.xlsx"), findings[0])
      self.assertIn("mixed fraction/percent", findings[0])

  def test_gate_runs_engineering_audit(self):
    self.assertIn("engineering_audit(checked_paths, workdir)", checks.GATE_SCRIPT)


def book(sheets):
  import openpyxl
  workbook = openpyxl.Workbook()
  workbook.remove(workbook.active)
  for title, rows in sheets.items():
    sheet = workbook.create_sheet(title)
    for row in rows:
      sheet.append(row)
  buf = io.BytesIO()
  workbook.save(buf)
  return buf.getvalue()


HEADER = ["id", "alpha", "beta"]
FULL = [HEADER, ["a", 10, 2], ["b", 16, 1]]
BLANKED = [HEADER, ["a", None, None], ["b", None, 1]]
UPDATED = [HEADER, ["a", 0, "=1+1"], ["b", 25, False]]
TRIMMED = [HEADER, ["b", 16, 1]]


def table_files(rows):
  """The same table in every structured format, loose and inside an archive."""
  text = "".join(",".join("" if v is None else str(v) for v in row) + "\n" for row in rows)
  doc = json.dumps({"items": [dict(zip(rows[0], row)) for row in rows[1:]]})
  workbook = book({"Data": rows})
  return {
      "t.csv": text.encode(), "t.json": doc.encode(), "t.xlsx": workbook,
      "c.zip": zipped(**{"t.csv": text}), "j.zip": zipped(**{"t.json": doc}),
      "x.zip": zipped(**{"t.xlsx": workbook}),
  }


class PopulatedFieldsTest(unittest.TestCase):

  def repair(self, before, after):
    """Real gate on both file sets, then the real accept/reject decision."""
    with tempfile.TemporaryDirectory() as d:
      work = pathlib.Path(d) / "work"
      work.mkdir()
      script = pathlib.Path(d) / "gate.py"
      script.write_text(checks.GATE_SCRIPT, encoding="utf-8")

      def gate(files):
        for old in work.iterdir():
          old.unlink()
        for name, data in files.items():
          (work / name).write_bytes(data)
        out = subprocess.run([sys.executable, str(script), str(work), "3600"],
                             capture_output=True, text=True, check=True, timeout=60).stdout
        return checks.parse_gate_output(out)

      first, second = gate(before), gate(after)
    self.assertTrue(first.ok and second.ok)
    self.assertEqual(len(first.populated_fields), len(before))
    session = types.SimpleNamespace(workdir="/app", log=mock.AsyncMock())
    with mock.patch.object(tournament, "rollback_workspace",
                           mock.AsyncMock(return_value=1)) as undo:
      accepted = asyncio.run(serve.reject_repair(session, first, second))
    if accepted is second:
      undo.assert_not_awaited()
      return ""
    self.assertIs(accepted, first)
    undo.assert_awaited_once()
    return session.log.await_args.args[0]

  def test_blanked_fields_roll_back_in_every_format(self):
    before, after = table_files(FULL), table_files(BLANKED)
    for name in before:
      with self.subTest(name):
        log = self.repair({name: before[name]}, {name: after[name]})
        self.assertIn("populated fields dropped", log)
        self.assertIn(name, log)

  def test_in_place_updates_and_row_deletions_are_accepted(self):
    before = table_files(FULL)
    for rows in (FULL, UPDATED, TRIMMED, FULL + [["c", 4, 1]]):
      after = table_files(rows)
      for name in before:
        with self.subTest(name=name, rows=rows):
          self.assertEqual(self.repair({name: before[name]}, {name: after[name]}), "")

  def test_row_deletion_does_not_hide_blanking(self):
    rows = [HEADER, ["a", 1, 2], ["b", 3, 4], ["c", 5, 6], ["d", 7, 8]]
    cut = [HEADER, ["a", None, None], ["b", None, None], ["c", 5, 6]]
    self.assertTrue(self.repair({"t.csv": table_files(rows)["t.csv"]},
                                {"t.csv": table_files(cut)["t.csv"]}))

  def test_json_dropped_keys_and_renamed_sheets(self):
    full = {"a": {"alpha": 1, "beta": 2, "gamma": 5}, "b": {"alpha": 3, "beta": 4}}
    cut = {"a": {}, "b": full["b"]}
    self.assertTrue(self.repair({"t.json": json.dumps(full).encode()},
                                {"t.json": json.dumps(cut).encode()}))
    old = {"t.xlsx": book({"Data": FULL})}
    self.assertEqual(self.repair(old, {"t.xlsx": book({"Renamed": FULL})}), "")
    self.assertTrue(self.repair(old, {"t.xlsx": book({"Renamed": BLANKED})}))

  def test_clearing_error_values_is_not_data_loss(self):
    bad = b"id,alpha,beta\na,nan,#REF!\n"
    self.assertEqual(self.repair({"t.csv": bad}, {"t.csv": b"id,alpha,beta\na,,\n"}), "")

  def test_field_map_is_bounded_in_serialized_size(self):
    with tempfile.TemporaryDirectory() as d:
      doc = json.dumps({f"{chr(233) * 70}{i}": [1] for i in range(40)})
      paths = [pathlib.Path(d) / f"{i}.json" for i in range(20)]
      for path in paths:
        path.write_text(doc, encoding="utf-8")
      fields = engineering_audit.populated_fields(paths)
    self.assertTrue(fields)
    self.assertLess(len(json.dumps(fields)), engineering_audit.MAX_FIELD_BYTES + 1000)

  def test_malformed_field_map_is_ignored(self):
    out = checks.parse_gate_output(json.dumps(
        {"checked": 1, "checked_paths": ["a"], "defects": [], "populated_fields": {"a": 3}}))
    self.assertTrue(out.ok)
    self.assertEqual(out.populated_fields, {})


def run_gate(files, root=None):
  """Real gate subprocess on `files`; returns (serialized bytes, outcome)."""
  with tempfile.TemporaryDirectory() as scratch:
    d = root or scratch
    work = pathlib.Path(d) / "work"
    work.mkdir(exist_ok=True)
    for name, data in files.items():
      (work / name).write_bytes(data)
    script = pathlib.Path(d) / "gate.py"
    script.write_text(checks.GATE_SCRIPT, encoding="utf-8")
    out = subprocess.run([sys.executable, str(script), str(work), "3600"],
                         capture_output=True, check=True, timeout=60).stdout.strip()
  return out, checks.parse_gate_output(out.decode("utf-8"))


def rejected(before, after):
  """The real accept/reject decision: the rollback log, or "" when accepted."""
  session = types.SimpleNamespace(workdir="/app", log=mock.AsyncMock())
  with mock.patch.object(tournament, "rollback_workspace", mock.AsyncMock(return_value=1)):
    accepted = asyncio.run(serve.reject_repair(session, before, after))
  return "" if accepted is after else session.log.await_args.args[0]


def outcome(defects=(), fields=None, **extra):
  return checks.GateOutcome(True, {"a"}, list(defects), 1, True, fields or {}, **extra)


class HydrogenReadinessTest(unittest.TestCase):

  def test_clash_advisory_and_stable_defect_identity(self):
    self.assertIn('[advisory] {count} candidate AABB clashes', checks.GATE_SCRIPT)
    line = engineering_audit.tag_defect("/o/m.ifc", "[advisory] 10 candidate AABB clashes")
    self.assertEqual(outcome([line]).hard_defects, [])
    ten = "/o/a.json: 10 road/corridor and building polygon intersections"
    two = ten.replace("10", "2")
    self.assertEqual(rejected(outcome([ten, "/o/b.py: x"]), outcome([two])), "")
    self.assertEqual(rejected(outcome(["m: 9 clashes, pairs: ['1/2']"]),
                              outcome(["m: 3 clashes, pairs: ['4/5']"])), "")
    for other in ("/o/c.json: 2 road/corridor and building polygon intersections", "/o/a.json: is empty"):
      self.assertIn("new defect", rejected(outcome([ten]), outcome([other])))
    key = engineering_audit.defect_key
    self.assertNotEqual(key("/o/rev2.ifc: is empty"), key("/o/rev3.ifc: is empty"))
    self.assertNotEqual(key("a: recalculation unchanged after perturbing B2"),
                        key("a: recalculation unchanged after perturbing B3"))

  def test_identity_survives_renumbering_and_line_cuts(self):
    wall = lambda i: f"/o/m.ifc: IfcWall #{i}: no tessellatable Body (bad face {i})"
    self.assertEqual(rejected(outcome([wall(10), wall(11)]), outcome([wall(57)])), "")
    self.assertIn("increased", rejected(outcome([wall(10)]), outcome([wall(57), wall(58)])))
    long = lambda n: f"/o/m.ifc: scale mismatch: bounds ({', '.join([str(n)] * 60)}) " + "tail " * 100
    key = engineering_audit.defect_key
    self.assertGreater(len(long(1)), 500)
    self.assertEqual(key(long(1)), key(long(123456)))
    report = engineering_audit.gate_report(1, True, ["a"], [long(7)] * 300, {})
    parsed = checks.parse_gate_output(report)
    self.assertTrue(parsed.truncated)
    self.assertEqual(engineering_audit.defect_identities(parsed.defects), {key(long(1)): 300})

  def test_unreadable_member_does_not_hide_other_findings(self):
    bad = json.dumps({"items": [{"load": 1}, {"load": 2}], "total": 5})
    data = bytearray(zipped(**{"locked.json": "{}", "z.json": bad}))
    for magic, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
      data[data.index(magic) + offset] |= 1  # encrypted flag
    _, result = run_gate({"s.zip": bytes(data)})
    self.assertTrue(result.ok)
    self.assertTrue(any("locked.json: archive member is unreadable" in d for d in result.hard_defects))
    self.assertTrue(any("expected 3" in d for d in result.defects))
    self.assertTrue(result.fields_complete)
    self.assertEqual(len(result.unmeasured), 1)

  def test_archive_budget_is_shared_across_nesting(self):
    inner = zipped(**{"a.txt": "x" * 40, "b.txt": "x" * 40})
    with tempfile.TemporaryDirectory() as d:
      path = pathlib.Path(d) / "s.zip"
      path.write_bytes(zipped(**{"0.txt": "x" * 40, "n.zip": inner}))
      for name, value in (("ARCHIVE_TOTAL_MEMBERS", 3), ("ARCHIVE_TOTAL_BYTES", len(inner) + 100)):
        with self.subTest(name), mock.patch.object(engineering_audit, name, value):
          problems, gaps = [], []
          found = list(engineering_audit.expand_deliverables([path], problems))
          self.assertEqual(len(found), 2)
          self.assertEqual([p[2] for p in problems], [False])
          engineering_audit.populated_fields([path], gaps)
          self.assertIn(None, gaps)

  def test_report_stays_within_bound_and_keeps_counts(self):
    hard = [f"/o/{i % 3}.csv: row {i} holds NaN" for i in range(3000)]
    hard += [f"/o/{chr(233) * 150}{i}: is empty" for i in range(400)]
    paths = [f"/o/{i}.csv" for i in range(300)]
    text = engineering_audit.gate_report(300, True, paths, hard + ["[advisory] a: b"] * 500, {})
    self.assertLessEqual(len(text.encode()), 85_000)
    result = checks.parse_gate_output(text)
    self.assertTrue(result.ok and result.truncated and result.complete)
    self.assertFalse(result.identities_complete)
    self.assertEqual(result.hard_count, 3400)
    self.assertEqual(result.checked_paths, set(paths))
    self.assertTrue(result.hard_defects)
    grouped = checks.parse_gate_output(engineering_audit.gate_report(1, True, ["a"], hard[:3000], {}))
    self.assertTrue(grouped.identities_complete and grouped.truncated)
    self.assertEqual(sum(engineering_audit.defect_identities(grouped.hard_defects).values()), 3000)
    fewer = checks.parse_gate_output(engineering_audit.gate_report(1, True, ["a"], hard[:30], {}))
    self.assertFalse(checks.new_defects(grouped, fewer))
    huge = engineering_audit.gate_report(300, True, [p + "x" * 600 for p in paths], hard, {})
    self.assertLessEqual(len(huge), 85_000)
    self.assertFalse(checks.parse_gate_output(huge).complete)

  def test_rollback_needs_severe_loss(self):
    fields = lambda count, path="a": {path: {"": [20, count, 4]}}
    before = outcome(["a: x", "a: is empty"], fields(40))
    same = ["a: x", "a: is empty"]
    self.assertEqual(rejected(before, outcome(same, fields(38))), "")
    self.assertEqual(rejected(before, outcome(same, fields(37))), "")  # under 10%
    self.assertIn("dropped", rejected(before, outcome(same, fields(30))))
    self.assertEqual(rejected(before, outcome(["a: x"], fields(30))), "")
    self.assertIn("dropped", rejected(before, outcome([], fields(0))))
    self.assertIn("vanished", rejected(before, outcome(["a: x"], {})))
    self.assertEqual(rejected(before, outcome(["a: x"], fields(40, "b"))), "")
    for extra in ({"fields_complete": False}, {"unmeasured": {"a"}}):
      self.assertEqual(rejected(before, outcome(["a: x"], {}, **extra)), "")

  def test_removed_archive_member_is_vanished(self):
    both = zipped(**{"a.csv": "x,y\n1,2\n", "b.csv": "x,y\n1,2\n"})
    with tempfile.TemporaryDirectory() as d:
      _, before = run_gate({"s.zip": both}, d)
      _, after = run_gate({"s.zip": zipped(**{"a.csv": "x,y\n1,2\n"})}, d)
    self.assertIn("vanished", rejected(before, after))

  def test_recalculation_needs_finite_outputs_and_shares_deadline(self):
    try:
      import openpyxl
    except ImportError:
      self.skipTest("openpyxl unavailable")
    with tempfile.TemporaryDirectory() as d:
      path = pathlib.Path(d) / "c.xlsx"
      path.write_bytes(book({"S": [[1, "=A1*2"]]}))
      timeouts = []

      def convert(args, *, timeout, **kwargs):
        timeouts.append(timeout)
        probe = pathlib.Path(args[-1])
        (pathlib.Path(args[-2]) / probe.name).write_bytes(probe.read_bytes())

      with mock.patch("shutil.which", return_value="soffice"), mock.patch("subprocess.run", convert):
        # openpyxl writes no cached values, so both outputs are None.
        self.assertEqual(engineering_audit.recalculation_probe(path), [])
        self.assertEqual(len(timeouts), 2)
        soon = engineering_audit.time.monotonic() + 2
        engineering_audit.recalculation_probe(path, deadline=soon)
        self.assertLessEqual(max(timeouts[2:]), 2)
        engineering_audit.recalculation_probe(path, deadline=soon - 10)
        self.assertEqual(len(timeouts), 4)

  def test_review_budget_ignores_advisories(self):
    worker = types.SimpleNamespace(answer="done")
    cap = lambda defects: serve.review_cap(1000, outcome(defects), worker, "task")
    self.assertEqual(cap(["[advisory] a: hint"]), cap([]))
    self.assertGreater(cap(["a: broken"]), cap([]))

  def test_vision_call_is_capped_and_retries_overload(self):
    valid = b'{"choices":[{"message":{"content":"ok"}}]}'
    for codes, calls, ok in (((429, 503), 3, True), ((429, 429, 429), 3, False), ((401,), 1, False)):
      with self.subTest(codes):
        seen = []

        def fetch(request, *, timeout):
          seen.append(json.loads(request.data)["max_tokens"])
          if len(seen) <= len(codes):
            raise vision_mcp.urllib.error.HTTPError(request.full_url, codes[len(seen) - 1], "", {}, None)
          return io.BytesIO(valid)

        with (mock.patch.dict(os.environ, VISION_BASE_URL="http://g/v1"),
              mock.patch.object(vision_mcp.urllib.request, "urlopen", side_effect=fetch),
              mock.patch.object(vision_mcp.time, "sleep")):
          if ok:
            self.assertEqual(vision_mcp.ask_model(b"x", "image/png", "q"), "ok")
          else:
            with self.assertRaisesRegex(ValueError, "HTTP"):
              vision_mcp.ask_model(b"x", "image/png", "q")
        self.assertEqual(seen, [vision_mcp.MODEL_MAX_TOKENS] * calls)

  def test_vision_call_renames_a_refused_output_limit(self):
    seen = []

    def fetch(request, *, timeout):
      seen.append(json.loads(request.data))
      if "max_tokens" in seen[-1]:
        raise vision_mcp.urllib.error.HTTPError(
            request.full_url, 400, "", {}, io.BytesIO(b"unsupported parameter: max_tokens"))
      return io.BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')

    with (mock.patch.dict(os.environ, VISION_BASE_URL="http://g/v1"),
          mock.patch.object(vision_mcp.urllib.request, "urlopen", side_effect=fetch)):
      self.assertEqual(vision_mcp.ask_model(b"x", "image/png", "q"), "ok")
    self.assertEqual(seen[-1]["max_completion_tokens"], vision_mcp.MODEL_MAX_TOKENS)
    self.assertNotIn("max_tokens", seen[-1])


if __name__ == "__main__":
  unittest.main()
