"""Deterministic checks: a final-answer seam and a zero-model-call file gate.

`final_answer` runs once per task on Hermes's answer; a check must never raise.
`deterministic_gate` runs `GATE_SCRIPT` inside the
task container through the session and returns defects in the deliverables:
empty or corrupt files, Excel formula errors, NaN/Inf cells, bad Python, PDF,
DOCX, ZIP or IFC files. IFC geometry checking uses IfcOpenShell when available.
It never raises, so a broken gate cannot lose an answer.
"""

from dataclasses import dataclass, field
import json
import re
import shlex
from typing import Callable

from engineering_audit import defect_identities

# Each check: answer text -> (possibly fixed answer, warning or "").
Check = Callable[[str], tuple[str, str]]
CHECKS: list[Check] = []

GATE_PATH = "/tmp/_deliverable_gate.py"

from pathlib import Path

GATE_SCRIPT = Path(__file__).with_name('geometry_digest.py').read_text(encoding='utf-8') + '\n' + Path(__file__).with_name('engineering_audit.py').read_text(encoding='utf-8') + r'''
import ast, hashlib, io, json, os, re, sys, time, zipfile
import xml.etree.ElementTree as ET
import importlib.util
import math
import statistics
import subprocess

SKIP = {"node_modules", "__pycache__", "site-packages"}
NAMED = {"submission.zip", "model.ifc", "solution.py"}
KNOWN = {".zip", ".xlsx", ".xlsm", ".docx", ".pdf", ".py", ".ifc"}
MAX_FILES, MAX_BYTES = 300, 100 * 1024 * 1024
STUB_MANIFEST = "/tmp/_stub_manifest.json"
STUB_RAISES = {"NotImplementedError", "SystemExit"}
IFC_MAX_PRODUCTS, IFC_FILE_SEC, IFC_TOTAL_SEC = 400, 20, 50
XL_ERR = re.compile(r"<(?:v|t)[^>]*>\s*(#(?:REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!))\s*</(?:v|t)>")
XL_NAN = re.compile(r"<(?:v|t)[^>]*>\s*([-+]?(?:nan|inf|infinity))\s*</(?:v|t)>", re.I)


def walk(root, recent_only):
  for d, dirs, files in os.walk(root):
    dirs[:] = [x for x in dirs if not x.startswith(".") and x not in SKIP
               and os.path.join(d, x) != "/tmp"]
    for f in files:
      p = os.path.join(d, f)
      try:
        fresh = os.path.getmtime(p) >= since
      except OSError:
        continue
      if not f.startswith(".") and (not recent_only or fresh or f in NAMED):
        yield p


def check(name, data, depth=0):
  ext = os.path.splitext(name)[1].lower()
  bad = []
  if not data:
    return ["is empty"] if ext in KNOWN else []
  if ext in (".zip", ".xlsx", ".xlsm", ".docx"):
    try:
      z = zipfile.ZipFile(io.BytesIO(data))
      broken = z.testzip()
    except Exception as e:
      return [f"is not a valid zip ({e})"]
    if broken:
      return [f"corrupt zip member {broken}"]
    names = z.namelist()
    if not names:
      bad.append("zip has no files")
    if ext in (".xlsx", ".xlsm"):
      if "xl/workbook.xml" not in names:
        bad.append("workbook.xml is missing")
      for n in names:
        if n.startswith("xl/worksheets/") or n == "xl/sharedStrings.xml":
          text = z.read(n).decode("utf-8", "replace")
          for rx, what in ((XL_ERR, "Excel error"), (XL_NAN, "NaN/Inf value")):
            hits = sorted({m.group(1) for m in rx.finditer(text)})
            if hits:
              bad.append(f"{what} {', '.join(hits)} in {n}")
    elif ext == ".docx":
      if "word/document.xml" not in names or not z.read("word/document.xml").strip():
        bad.append("word/document.xml is missing or empty")
      else:
        try:
          body = ET.fromstring(z.read("word/document.xml")).find("{*}body")
          if body is None:
            bad.append("Word document has no body")
          elif not any((node.text or "").strip() for node in body.iterfind(".//{*}t")) and not any(
              node.tag.rsplit("}", 1)[-1] in {"drawing", "pict", "object", "altChunk"}
              for node in body.iter()):
            bad.append("Word document body is blank")
        except ET.ParseError:
          bad.append("word/document.xml is malformed")
    elif depth < 2:
      for info in z.infolist():
        if not info.is_dir() and info.file_size <= MAX_BYTES:
          for msg in check(info.filename, z.read(info), depth + 1):
            bad.append(f"inside {info.filename}: {msg}")
  elif ext == ".pdf":
    if not data.startswith(b"%PDF-"):
      bad.append("does not start with %PDF-")
  elif ext == ".py":
    try:
      compile(data, name, "exec")
    except Exception as e:
      bad.append(f"Python syntax error: {e}")
  elif ext == ".ifc":
    if not data.lstrip().startswith(b"ISO-10303-21;"):
      bad.append("does not start with ISO-10303-21;")
    if b"END-ISO-10303-21;" not in data[-4096:]:
      bad.append("lacks END-ISO-10303-21;")
  return bad


def raise_name(node):
  target = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
  return getattr(target, "id", None)


def only_stubs(data):
  """True when every function is empty or raises NotImplementedError/SystemExit."""
  try:
    tree = ast.parse(data)
  except Exception:
    return False
  found = []

  def trivial(body, top):
    for n in body:
      if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):
        continue
      if isinstance(n, (ast.Pass, ast.Import, ast.ImportFrom)):
        continue
      if top and isinstance(n, (ast.Assign, ast.AnnAssign)):
        continue
      if isinstance(n, ast.Return) and (n.value is None or isinstance(n.value, ast.Constant)):
        continue
      if isinstance(n, ast.Raise) and n.exc is not None and raise_name(n) in STUB_RAISES:
        found.append(n)
        continue
      if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
        func = n.value.func
        if getattr(func, "id", getattr(func, "attr", None)) in ("exit", "_exit"):
          found.append(n)
          continue
      if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
        if not trivial(n.body, False):
          return False
        continue
      if isinstance(n, ast.ClassDef):
        if not trivial(n.body, True):
          return False
        continue
      return False
    return True

  return trivial(tree.body, True) and bool(found)


def stub_defects(p, data, shipped):
  """Flags a code deliverable that is still the shipped stub or only raises."""
  name = os.path.basename(p)
  if name not in NAMED and not p.startswith("/output/"):
    return []
  if not name.lower().endswith(".py"):
    return []
  old = shipped.get(p)
  if old and old[0] == hashlib.sha256(data).hexdigest() and old[1] == len(data):
    return ["unchanged from the shipped stub (byte-identical): the code deliverable was never implemented"]
  if only_stubs(data):
    return ["contains only stubs that raise NotImplementedError/SystemExit: no real implementation"]
  return []


def bounds(points):
  axes = tuple(zip(*points))
  return tuple(map(min, axes)), tuple(map(max, axes))


def check_ifc_geometry(path):
  try:
    import ifcopenshell
    import ifcopenshell.geom as geom

    settings = geom.settings()
    settings.set("use-world-coords", True)
    settings.set("convert-back-units", False)
  except Exception:
    return []

  try:
    model = ifcopenshell.open(path)
    products = model.by_type("IfcProduct")
  except Exception as e:
    return [f"IFC could not be parsed ({e})"]

  bad, sizes, centroids, boxes = [], [], [], []
  checked = 0
  for product in products:
    reps = getattr(product.Representation, "Representations", ()) or ()
    bodies = [rep for rep in reps if rep.is_a("IfcShapeRepresentation")
              and (rep.RepresentationIdentifier or "").strip().lower() == "body"]
    if not bodies:
      continue
    checked += 1
    corners = []
    for body in bodies:
      try:
        # Select Body explicitly so another representation cannot mask its failure.
        shape = geom.create_shape(settings, product, body)
        verts = shape.geometry.verts
        if not verts or len(verts) % 3 or not all(map(math.isfinite, verts)):
          raise ValueError("empty, malformed or non-finite vertices")
        axes = (verts[axis::3] for axis in range(3))
        limits = [(min(axis), max(axis)) for axis in axes]
        corners.extend(zip(*limits))
      except Exception as e:
        bad.append(f"{product.is_a()} #{product.id()}: no tessellatable Body ({e})")
        break
    else:
      low, high = bounds(corners)
      if product.is_a() not in ("IfcSpace", "IfcOpeningElement", "IfcSite", "IfcBuilding", "IfcBuildingStorey"):
        boxes.append((str(product.id()), low, high))
      sizes.append(math.dist(low, high))
      centroids.append(tuple(a / 2 + b / 2 for a, b in zip(low, high)))
    if checked >= IFC_MAX_PRODUCTS:
      break

  if boxes and len(sys.argv) > 3:
    low, high = bounds([corner for _, lo, hi in boxes for corner in (lo, hi)])
    for source in json.loads(sys.argv[3]):
      limits = {}
      try:
        geometry_summary(source, limits)
      except (OSError, ValueError, IndexError):
        continue
      if scale_warning(low, high, limits):
        bad.append(f"possible 1000x scale mismatch vs {source}: IFC world bounds (m) {low} to {high}; source bounds {limits}; {geometry_summary(path)}")
  count, pairs = spatial_pairs(boxes)
  if count:
    bad.append(f"[advisory] {count} candidate AABB clashes (including contact), pairs: {pairs}")
  if len(sizes) >= 5:
    median_size = statistics.median(sizes)
    span = math.dist(*bounds(centroids))
    if median_size > 0.1 and span < 0.5 * median_size:
      bad.append(f"unit-scale or placement collapse suspected: {len(sizes)} products "
                 f"have a centroid span of {span:.3g} m and a median bounding-box "
                 f"diagonal of {median_size:.3g} m")
  return bad


def run_ifc_geometry(path, timeout, sources):
  # Native tessellation can hang or crash. Isolate it from the fast checks.
  try:
    result = subprocess.run(
        [sys.executable, __file__, "--ifc-geometry", path, json.dumps(sources)], timeout=timeout,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
    )
    defects = json.loads(result.stdout.splitlines()[-1])
    return defects if isinstance(defects, list) else []
  except (OSError, subprocess.SubprocessError, ValueError, IndexError):
    return []


if sys.argv[1] == "--ifc-geometry":
  try:
    defects = check_ifc_geometry(sys.argv[2])
  except Exception:
    defects = []
  print(json.dumps(defects))
  sys.exit(0)

workdir, elapsed = sys.argv[1], float(sys.argv[2])
since = time.time() - elapsed - 5
expected = json.loads(sys.argv[3]) if len(sys.argv) > 3 else []
paths, seen = [], set()
missing = []
skipped = 0
for name in expected:
  if os.path.isfile(name):
    paths.append(name)
    seen.add(os.path.realpath(name))
  else:
    missing.append(f"{name}: required output missing")
roots = [("/output", False)] + ([(workdir, True)] if workdir not in ("", "/") else [])
for root, recent in roots:
  if os.path.isdir(root):
    for p in walk(root, recent):
      real = os.path.realpath(p)
      if real not in seen:
        if len(paths) >= MAX_FILES:
          skipped += 1
          continue
        seen.add(real)
        paths.append(p)
try:
  with open(STUB_MANIFEST) as fh:
    shipped = json.load(fh)
except Exception:
  shipped = {}
defects, ifc_paths, checked_paths = missing, [], []
for p in paths:
  try:
    size = os.path.getsize(p)
    if size > MAX_BYTES:
      skipped += 1
      continue
    with open(p, "rb") as fh:
      raw = fh.read()
    if raw:
      checked_paths.append(p)
    elif p in expected and os.path.splitext(p)[1].lower() not in KNOWN:
      defects.append(f"{p}: is empty")
    msgs = check(p, raw)
    if p.lower().endswith(".py"):
      msgs += stub_defects(p, raw, shipped)
    defects += [f"{p}: {m}" for m in msgs]
    if not msgs and p.lower().endswith(".ifc"):
      ifc_paths.append(p)
  except Exception as e:
    defects.append(f"{p}: unreadable ({e})")
if ifc_paths and importlib.util.find_spec("ifcopenshell") is not None:
  sources = [str(q) for q in Path(workdir).rglob("*") if q.suffix.lower() in (".ply", ".csv") and os.path.realpath(q) not in seen][:20]
  deadline = time.monotonic() + IFC_TOTAL_SEC
  for p in ifc_paths:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
      break
    defects += [tag_defect(p, m) for m in run_ifc_geometry(p, min(remaining, IFC_FILE_SEC), sources)]
defects.extend(engineering_audit(checked_paths, workdir))
gaps = []
try:
  fields, measured = populated_fields(checked_paths, gaps), True
except Exception:
  fields, measured = {}, False
print(gate_report(len(checked_paths), bool(checked_paths) and not skipped, checked_paths, defects, fields,
                  [g for g in gaps if g], measured and None not in gaps))
'''


STUB_PATH = "/tmp/_stub_snapshot.py"
STUB_MANIFEST = "/tmp/_stub_manifest.json"

# Run once at task start: hashes of the .py files the task shipped, so a code
# deliverable left byte-identical to its stub can be flagged by the gate.
STUB_SCRIPT = r'''
import hashlib, json, os, sys

manifest, workdir = sys.argv[1], sys.argv[2]
SKIP = {"node_modules", "__pycache__", "site-packages"}
if os.path.exists(manifest):
  sys.exit(0)
found, n = {}, 0
for d, dirs, files in os.walk(workdir):
  dirs[:] = [x for x in dirs if not x.startswith(".") and x not in SKIP]
  for f in files:
    p = os.path.join(d, f)
    if f.lower().endswith(".py") and not f.startswith("."):
      try:
        if os.path.getsize(p) <= 512 * 1024 and n < 2000:
          with open(p, "rb") as fh:
            data = fh.read()
          found[p] = [hashlib.sha256(data).hexdigest(), len(data)]
          n += 1
      except OSError:
        pass
with open(manifest, "w") as fh:
  json.dump(found, fh)
'''


async def snapshot_stubs(session) -> bool:
  """Records hashes of the shipped .py files; never raises. True when saved."""
  workdir = getattr(session, "workdir", "") or ""
  if workdir in ("", "/"):
    return False
  try:
    await session.write_file(STUB_PATH, STUB_SCRIPT)
    result = await session.exec(
        f"python3 {STUB_PATH} {STUB_MANIFEST} {shlex.quote(workdir)}", 60
    )
    return int(result.get("exit_code", 1)) == 0
  except Exception:  # pylint: disable=broad-exception-caught
    return False


@dataclass
class GateOutcome:
  ok: bool = False
  checked_paths: set[str] = field(default_factory=set)
  defects: list[str] = field(default_factory=list)
  checked: int = 0
  complete: bool = True
  # {file: {sheet/key: [rows, populated fields, widest row]}}
  populated_fields: dict[str, dict[str, list[int]]] = field(default_factory=dict)

  # Hard defects before grouping or capping; None when `defects` is all of them.
  hard_total: int | None = None
  truncated: bool = False
  # False when some hard defect identities did not fit in the report.
  identities_complete: bool = True
  # False when `populated_fields` may omit files that still exist.
  fields_complete: bool = True
  unmeasured: set[str] = field(default_factory=set)

  @property
  def hard_defects(self) -> list[str]:
    """Defects that gate repairs; soft `[advisory]` hints are excluded."""
    return [d for d in self.defects if not d.startswith(ADVISORY_PREFIX)]

  @property
  def hard_count(self) -> int:
    return len(self.hard_defects) if self.hard_total is None else self.hard_total


ADVISORY_PREFIX = "[advisory]"
# Automatic rollback is reserved for severe loss: this many cells and this share.
SEVERE_LOST_FIELDS, SEVERE_LOST_SHARE = 3, 0.10


def new_defects(before: GateOutcome, after: GateOutcome) -> bool:
  """Tells whether a hard defect identity appeared or multiplied."""
  # With identities hidden in `before`, only the hard count is comparable.
  return before.identities_complete and bool(
      defect_identities(after.hard_defects) - defect_identities(before.hard_defects))


def lost_fields(before: GateOutcome, after: GateOutcome) -> str:
  """Describes severe data loss caused by a repair, or returns ""."""
  improved = after.hard_count < before.hard_count
  total = lambda tables: sum(t[1] for t in tables.values())
  for path, old in before.populated_fields.items():
    new = after.populated_fields.get(path)
    had = total(old)
    if new is None:
      renamed = any(name not in before.populated_fields and total(tables) >= had
                    for name, tables in after.populated_fields.items())
      if had and after.fields_complete and path not in after.unmeasured and not renamed:
        return f"previously measured structured file vanished: {path}"
      continue
    if had >= SEVERE_LOST_FIELDS and not total(new):
      return f"populated fields dropped in {path} ({had} -> 0)"
    if improved:
      continue
    # Renamed, added or removed tables are compared as whole-file totals.
    if old.keys() != new.keys():
      old, new = ({"": [sum(t[0] for t in side.values()), total(side),
                        max((t[2] for t in side.values()), default=0)]} for side in (old, new))
    for name, (rows, count, widest) in old.items():
      rows_after, count_after, _ = new[name]
      # Deleted rows can explain at most a full row of fields each.
      lost = count - count_after - max(rows - rows_after, 0) * widest
      if lost >= SEVERE_LOST_FIELDS and lost >= count * SEVERE_LOST_SHARE:
        label = f"{path} [{name}]" if name else path
        return f"populated fields dropped in {label} ({count} -> {count_after})"
  return ""


def _field_map(value) -> dict:
  valid = isinstance(value, dict) and all(
      isinstance(tables, dict) and all(
          isinstance(t, list) and len(t) == 3 and all(type(n) is int for n in t)
          for t in tables.values())
      for tables in value.values())
  return value if valid else {}


_OUTPUT_PATH = re.compile(
    r"""(?<![\w:/])(?:(?P<quote>[`"'])(?P<quoted>/(?:output|filesystem|app)/[\w./ ()-]+\.\w+)(?P=quote)"""
    r"""|(?P<plain>/(?:output|filesystem|app)/[\w./-]+\.\w+))(?=$|[\s.,;)])""")
_OUTPUT_ACTION = re.compile(
    r"(?i)^(?:[-*]\s+|\d+[.)]\s+)?(?:please\s+)?(?:you (?:must|should) )?"
    r"(?:save|submit|write|create|deliver|output|export|produce|put|place|provide)\b")
_NON_DIRECTIVE = re.compile(
    r"(?i)\b(?:not|never|don't|avoid|optional|example|e\.g|unless|if|instead of|rather than)\b")


def required_outputs(instruction: str) -> list[str]:
  """Find explicit destinations without depending on deliverable names or types."""
  paths = set()
  for match in _OUTPUT_PATH.finditer(instruction):
    path = match["plain"] or match["quoted"]
    if any(part in ("", ".", "..") for part in path.split("/")[1:]):
      continue
    # Inspect only this sentence. A source path after "from" or "using"
    # must never become a repair target. Allow compound imperatives.
    prefix = instruction[max(0, match.start()-512):match.start()]
    sentence = re.split(r"[;\n]|[.!?]\s+", prefix)[-1].strip()
    if _NON_DIRECTIVE.search(sentence):
      continue
    clauses = re.split(r"(?i)\band\s+(?:then\s+)?", sentence)
    action = _OUTPUT_ACTION.match(clauses[-1]) or _OUTPUT_ACTION.match(sentence)
    if not action:
      continue
    tail = action.string[action.end():].strip()
    if not tail or re.search(r"(?i)(?:^|\s)(?:as|to|at|in|into)\s*:?$|^:$", tail):
      paths.add(path)
    if len(paths) >= 50:
      break
  return sorted(paths)


def parse_gate_output(output: str) -> GateOutcome:
  """Parses the gate report, preserving a clean result and a failed run separately."""
  for line in reversed((output or "").strip().splitlines()):
    if line.startswith("{"):
      try:
        payload = json.loads(line)
        count = payload["checked"]
        paths, defects = payload["checked_paths"], payload["defects"]
        if (type(count) is int and isinstance(paths, list)
            and len(paths) <= count and all(isinstance(p, str) and p for p in paths)
            and isinstance(defects, list) and all(isinstance(d, str) for d in defects)):
          outcome = GateOutcome(True, set(paths), [d[:500] for d in defects], count,
                                count > 0 and payload.get("complete", True) is True,
                                _field_map(payload.get("populated_fields")))
          total = payload.get("hard_total")
          if type(total) is int:
            outcome.hard_total = max(total, len(outcome.hard_defects))
          outcome.truncated = payload.get("truncated") is True
          outcome.identities_complete = payload.get("identities_complete", True) is True
          raw = payload.get("populated_fields")
          outcome.fields_complete = (raw is not None and outcome.populated_fields == raw
                                     and payload.get("fields_complete", True) is True)
          gaps = payload.get("unmeasured")
          if isinstance(gaps, list):
            outcome.unmeasured = {g for g in gaps if isinstance(g, str)}
          return outcome
      except (ValueError, KeyError, TypeError):
        pass
      break
  return GateOutcome()


async def deterministic_gate(session, elapsed_sec: float) -> GateOutcome:
  """Checks deliverables in the task container and reports execution failures."""
  outcome = GateOutcome()
  try:
    expected = required_outputs(getattr(session, "instruction", ""))
    await session.write_file(GATE_PATH, GATE_SCRIPT)
    result = await session.exec(
        f"python3 {GATE_PATH} {shlex.quote(session.workdir)}"
        f" {max(elapsed_sec, 0):.0f} {shlex.quote(json.dumps(expected))}",
        120,
    )
    if (result.get("exit_code") == 0
        and not result.get("timed_out") and not result.get("truncated")):
      outcome = parse_gate_output(result.get("output", ""))
  except Exception:  # pylint: disable=broad-exception-caught
    pass
  try:
    summary = (f"checked {outcome.checked} files, {len(outcome.defects)} defects"
               if outcome.ok else "deliverable gate failed")
    if outcome.ok and not outcome.complete:
      summary += " (incomplete coverage)"
    await session.log(f"checks.py: {summary}")
  except Exception:  # pylint: disable=broad-exception-caught
    pass
  return outcome


def final_answer(answer: str, fallback: str = "") -> tuple[str, list[str]]:
  """Cleans up and checks the final answer.

  Args:
    answer: Hermes's final answer text.
    fallback: Text to use when `answer` is empty (the last streamed text).

  Returns:
    A tuple of `(answer_to_send, warnings)`. The answer is never empty.
  """
  text = str(answer or fallback or "").strip()
  warnings: list[str] = []
  for check in CHECKS:
    try:
      text, warning = check(text)
    except Exception as exc:  # pylint: disable=broad-exception-caught
      warning = f"{getattr(check, '__name__', 'check')} failed: {exc}"
    if warning:
      warnings.append(warning)
  return text or "(no final answer was produced)", warnings


# Structural signatures of a raw API/CLI failure. A bare number or word such as
# "503" or "overloaded" is ordinary engineering text, so each must be anchored.
_ERROR_MESSAGE = re.compile(
    r"\A\W{0,3}(?:"
    r"hermes exited with code"
    r"|[\w./-]+ rate-limited every one of \d+ attempts"
    r"|API (?:call|request) failed"
    r"|(?:[\w.]*(?:RateLimit|API|Server|ServiceUnavailable|MidStreamFallback)"
    r"\w*(?:Error|Exception))\b"
    r"|Error(?: code)?\s*:\s*(?:429|5\d\d)\b"
    r"|HTTP(?:/[\d.]+)?\s*(?:Error\s*)?:?\s*(?:429|5\d\d)\b"
    r"|(?:429|5\d\d)\s+(?:Too Many Requests|Internal Server Error|Bad Gateway"
    r"|Service (?:Temporarily )?Unavailable|Gateway Time-?out)"
    r"|Too Many Requests\s*(?:$|[:.(])|RESOURCE_EXHAUSTED|Resource (?:has been )?exhausted"
    r"|[\[{]\s*[{]?\s*\"error\"\s*:"
    r")",
    re.I,
)
_PROVIDER_DUMP = re.compile(r"Provider said:\s*HTTP\s*[45]\d\d\b")
# transient rate-limit / overload markers, applied only to turns that failed
_TRANSIENT = re.compile(
    r"\b429\b|\b503\b|too many requests|resource[ _](?:has been )?exhausted"
    r"|rate[- _]?limit|overloaded",
    re.I,
)


def is_error_message(text: str) -> bool:
  """Tells whether `text` is a raw API/CLI failure, not an engineering answer."""
  text = (text or "").strip()
  return bool(_ERROR_MESSAGE.match(text) or _PROVIDER_DUMP.search(text[:1000]))


def is_transient_error(text: str) -> bool:
  """Tells whether failure output names a rate limit or overload."""
  return bool(_TRANSIENT.search(text or ""))


_VERDICT = re.compile(r"VERDICT\s*:\s*\**\s*(PASS|FAIL)\b", re.I)


_FAILURE_LINE = re.compile(
    r"^\s*(?:(?:[-*+]|\d+[.)])\s+)?[*_]{0,2}"
    r"(?:FAIL[*_]{0,2}\s*:|\[FAIL\]|HARD_FAIL\b|"
    r"CHECK\b(?P<check>.*?)\bFAIL\b(?=[*_]*(?:\s*[:.!-]|\s*$)))",
    re.I,
)
_NEGATED_FAILURE = re.compile(r"\b(?:0|no|without)\s+[*_]*$", re.I)


def parse_verdict(text: str, default: str = "UNKNOWN") -> tuple[str, str]:
  """Parses the last `VERDICT: PASS|FAIL` line of a peer review.

  Returns:
    `(verdict, details)` where details is the text after the verdict line.
    An explicit PASS with a standalone defect line returns FAIL and those lines.
    Without a verdict or a defect line the verdict is `default`.
  """
  matches = list(_VERDICT.finditer(text or ""))
  if matches and matches[-1].group(1).upper() == "FAIL":
    return "FAIL", text[matches[-1].end():].strip()
  defects = []
  for line in text.splitlines():
    defect = _FAILURE_LINE.match(line)
    if defect and not _NEGATED_FAILURE.search(defect.group("check") or ""):
      defects.append(line.strip())
  if defects:
    return "FAIL", "\n".join(defects)
  return ("PASS" if matches else default), ""
