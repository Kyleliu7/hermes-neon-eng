"""Deterministic checks: a final-answer seam and a zero-model-call file gate.

`final_answer` runs once per task on Hermes's answer; a check must never raise.
`deterministic_gate` runs `GATE_SCRIPT` (Python standard library only) inside the
task container through the session and returns defects in the deliverables:
empty or corrupt files, Excel formula errors, NaN/Inf cells, bad Python, PDF,
DOCX, ZIP or IFC files. It never raises, so a broken gate cannot lose an answer.
"""

import json
import re
import shlex
from typing import Callable

# Each check: answer text -> (possibly fixed answer, warning or "").
Check = Callable[[str], tuple[str, str]]
CHECKS: list[Check] = []

GATE_PATH = "/tmp/_deliverable_gate.py"

GATE_SCRIPT = r'''
import io, json, os, re, sys, time, zipfile

workdir, elapsed = sys.argv[1], float(sys.argv[2])
since = time.time() - elapsed - 5
SKIP = {"node_modules", "__pycache__", "site-packages"}
NAMED = {"submission.zip", "model.ifc", "solution.py"}
KNOWN = {".zip", ".xlsx", ".xlsm", ".docx", ".pdf", ".py", ".ifc"}
MAX_FILES, MAX_BYTES = 300, 100 * 1024 * 1024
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


paths, seen = [], set()
roots = [("/output", False)] + ([(workdir, True)] if workdir not in ("", "/") else [])
for root, recent in roots:
  if os.path.isdir(root):
    for p in walk(root, recent):
      real = os.path.realpath(p)
      if real not in seen and len(paths) < MAX_FILES:
        seen.add(real)
        paths.append(p)
defects = []
for p in paths:
  try:
    size = os.path.getsize(p)
    if size > MAX_BYTES:
      continue
    with open(p, "rb") as fh:
      msgs = check(p, fh.read())
    defects += [f"{p}: {m}" for m in msgs]
  except Exception as e:
    defects.append(f"{p}: unreadable ({e})")
print(json.dumps({"checked": len(paths), "defects": defects}))
'''


def parse_gate_output(output: str) -> list[str]:
  """Returns the defect list from the gate script's output, or `[]`."""
  for line in reversed((output or "").strip().splitlines()):
    if line.startswith("{"):
      try:
        defects = json.loads(line).get("defects", [])
      except (ValueError, AttributeError):
        return []
      return [str(d)[:500] for d in defects][:50]
  return []


def gate_summary(output: str, defects: int) -> str:
  """Returns `checked N files, M defects` from the gate script's output."""
  checked = "?"
  for line in reversed((output or "").strip().splitlines()):
    if line.startswith("{"):
      try:
        checked = str(int(json.loads(line).get("checked")))
      except (ValueError, TypeError, AttributeError):
        pass
      break
  return f"checked {checked} files, {defects} defects"


async def deterministic_gate(session, elapsed_sec: float) -> list[str]:
  """Checks the deliverables in the task container without calling the model.

  Args:
    session: The task session (needs `workdir`, `write_file` and `exec`).
    elapsed_sec: Seconds since the task began; picks files modified since then.

  Returns:
    A list of critical defects as `path: message`; empty when clean or when the
    gate itself could not run.
  """
  try:
    await session.write_file(GATE_PATH, GATE_SCRIPT)
    result = await session.exec(
        f"python3 {GATE_PATH} {shlex.quote(session.workdir)}"
        f" {max(elapsed_sec, 0):.0f}",
        120,
    )
    output = result.get("output", "")
    defects = parse_gate_output(output)
    await session.log(f"checks.py: {gate_summary(output, len(defects))}")
    return defects
  except Exception:  # pylint: disable=broad-exception-caught
    return []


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


_VERDICT = re.compile(r"VERDICT\s*:\s*\**\s*(PASS|FAIL)\b", re.I)


def parse_verdict(text: str) -> tuple[str, str]:
  """Parses the last `VERDICT: PASS|FAIL` line of a peer review.

  Returns:
    `(verdict, details)` where details is the text after the verdict line.
    Defaults to `("PASS", "")` unless an explicit FAIL is found.
  """
  matches = list(_VERDICT.finditer(text or ""))
  if matches and matches[-1].group(1).upper() == "FAIL":
    return "FAIL", text[matches[-1].end():].strip()
  return "PASS", ""
