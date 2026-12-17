"""Zero-model-cost project pre-scan: inventory + chronological authority map.

On a full engineering task a small stdlib-only script runs inside the task
container before the worker starts. It lists the input files by type, sorts
`.eml` emails oldest -> newest, lists `.xlsx` sheet names and flags revision
markers in file names and headers. The bounded text it prints is added to the
worker and verifier instructions. Nothing here may raise or block startup.
"""

from __future__ import annotations

import shlex
from pathlib import Path

from typing import Any

SCAN_PATH = "/tmp/_prescan.py"
MAX_CHARS = 5500
TRUNCATED = "\n  ... (truncated)"

SCAN_SCRIPT = Path(__file__).with_name('geometry_digest.py').read_text(encoding='utf-8') + r'''
import datetime, email.parser, email.policy, email.utils, os, re, subprocess, sys, zipfile
import xml.etree.ElementTree as ET

root, LIMIT = sys.argv[1], max(0, min(int(sys.argv[2]), 5500))
SKIP = {"node_modules", "__pycache__", "site-packages"}
MAX_FILES, MAX_PER_TYPE, MAX_PROV = 600, 25, 25
REV = re.compile(
    r"(?<![A-Za-z0-9])(rev(?:ision)?[ _.-]?[A-Za-z0-9]{1,3}|r[0-9]{1,2}|v[0-9]{1,2}(?:\.[0-9]+)?"
    r"|addend(?:um|a)|superseded|supersedes|obsolete|final|draft|as[ _-]?built|"
    r"(?:19|20)[0-9]{2}[-_.]?[01][0-9][-_.]?[0-3][0-9])(?![A-Za-z0-9])", re.I)
BODY_HINT = re.compile(r"(supersed\w*|addend\w*|revis\w*|replac\w*|obsolete|disregard|instead of)", re.I)
DOC_DATE = re.compile(
    r"(?:(?:19|20)[0-9]{2}[-/.][01]?[0-9][-/.][0-3]?[0-9]|"
    r"[01]?[0-9]/[0-3]?[0-9]/(?:19|20)[0-9]{2}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+[0-3]?[0-9],?\s+(?:19|20)[0-9]{2})", re.I)
DOC_REV = re.compile(r"\b(rev(?:ision)?\.?\s*[A-Za-z0-9]{1,4}|addend(?:um|a)\s*[A-Za-z0-9]{1,3})\b", re.I)


def walk():
  for d, dirs, files in os.walk(root):
    dirs[:] = sorted(x for x in dirs if not x.startswith(".") and x not in SKIP
                     and os.path.join(d, x) != "/tmp")
    for f in sorted(files):
      if f.startswith("."):
        continue
      yield os.path.join(d, f)


def rel(p):
  r = os.path.relpath(p, root)
  return p if r.startswith("..") else r


def header(msg, name, width):
  value = " ".join(str(msg.get(name) or "").split())
  if len(value) > width:
    prefix = value[:width - 3]
    if name in ("To", "Cc") and "," in prefix:
      prefix = prefix.rsplit(",", 1)[0]
    value = prefix.rstrip() + "..."
  return value


def eml_info(p):
  try:
    with open(p, "rb") as fh:
      msg = email.parser.BytesParser(policy=email.policy.default).parse(fh, headersonly=False)
    raw = str(msg.get("Date") or "")
    try:
      when = email.utils.parsedate_to_datetime(raw)
      if when and when.tzinfo:
        when = when.astimezone(datetime.timezone.utc)
      key = when.replace(tzinfo=None).isoformat(" ", "seconds") if when else ""
    except Exception:
      key = ""
    body = ""
    try:
      part = msg.get_body(preferencelist=("plain", "html"))
      body = part.get_content() if part else ""
    except Exception:
      pass
    hint = BODY_HINT.search(str(body)[:20000])
    return (key, key[:16] or header(msg, "Date", 30) or "undated",
            header(msg, "From", 60), header(msg, "To", 100),
            header(msg, "Cc", 100), header(msg, "Subject", 70),
            hint.group(1).lower() if hint else "")
  except Exception:
    return ("", "unreadable", "", "", "", "", "")


def xlsx_sheets(p):
  try:
    with zipfile.ZipFile(p) as z:
      tree = ET.fromstring(z.read("xl/workbook.xml"))
    return [e.get("name", "?") for e in tree.iter() if e.tag.endswith("}sheet") or e.tag == "sheet"]
  except Exception:
    return None


def doc_head_text(p, ext):
  try:
    if ext in (".txt", ".md", ".csv"):
      with open(p, "r", encoding="utf-8", errors="ignore") as fh:
        return fh.read(3000)
    if ext == ".docx":
      with zipfile.ZipFile(p) as z:
        parts = [n for n in ("word/header1.xml", "word/document.xml") if n in z.namelist()]
        chunks = []
        for n in parts:
          xml = z.read(n).decode("utf-8", errors="ignore")
          chunks.append(re.sub(r"<[^>]+>", " ", xml))
        return " ".join(chunks)[:3500]
    if ext == ".pdf":
      try:
        r = subprocess.run(
            ["pdftotext", "-f", "1", "-l", "2", p, "-"],
            capture_output=True, text=True, timeout=2, check=False)
        if r.returncode == 0 and r.stdout.strip():
          return r.stdout[:3500]
      except Exception:
        pass
  except Exception:
    pass
  return ""


def doc_provenance(p, ext):
  txt = doc_head_text(p, ext)
  if not txt:
    return None
  revs = list(dict.fromkeys(" ".join(m.group(1).split()) for m in DOC_REV.finditer(txt)))[:4]
  dates = list(dict.fromkeys(" ".join(m.group(0).split()) for m in DOC_DATE.finditer(txt)))[:4]
  if not revs and not dates:
    return None
  return (revs, dates)


groups, emls, flags, sheets, prov = {}, [], [], [], []
for i, p in enumerate(walk()):
  ext = os.path.splitext(p)[1].lower() or "(none)"
  if ext == ".eml":
    emls.append((eml_info(p), rel(p)))
  if i >= MAX_FILES and ext != ".eml":
    continue
  groups.setdefault(ext, []).append(p)
  base = os.path.basename(p)
  marks = sorted({m.group(1).lower() for m in REV.finditer(os.path.splitext(base)[0])})
  if marks and ext != ".eml":
    flags.append((rel(p), marks))
  if ext in (".pdf", ".docx", ".txt", ".md") and len(prov) < MAX_PROV:
    info = doc_provenance(p, ext)
    if info:
      prov.append((rel(p), info[0], info[1]))
  if ext in (".xlsx", ".xlsm") and len(sheets) < 15:
    names = xlsx_sheets(p)
    if names is not None:
      sheets.append((rel(p), names))
      for s in names:
        m = sorted({x.group(1).lower() for x in REV.finditer(s)})
        if m:
          flags.append((rel(p) + " [sheet " + s[:30] + "]", m))

out = ["PROJECT INVENTORY & CHRONOLOGICAL AUTHORITY MAP (automatic pre-scan)"]
digest = []
for ext in (".ply", ".ifc", ".dxf", ".csv"):
  for path in groups.get(ext, []):
    if sum(map(len, digest)) >= 2450:
      break
    try:
      info = geometry_summary(path)
      if info:
        digest.append(f"{rel(path)}: {info}"[:600])
    except (OSError, ValueError, IndexError, csv.Error):
      pass
if digest:
  out.append("Geometry digest:\n" + "\n".join(digest)[:2450])
total = sum(len(v) for v in groups.values())
out.append("Files by type (%d): " % total + ", ".join(
    "%s x%d" % (k, len(v)) for k, v in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))))
if emls:
  title = "Emails, oldest -> newest (check routing and whether later messages supersede earlier ones):"
  rows = []
  for i, ((_, when, frm, to, cc, subj, hint), path) in enumerate(
      sorted(emls, key=lambda e: (e[0][0], e[1])), 1):
    cc_field = " | Cc: " + cc if cc else ""
    rows.append("  %d. Date: %s | From: %s | To: %s%s | Subject: %s | %s%s" % (
        i, when, frm, to, cc_field, subj, path, " | mentions: " + hint if hint else ""))
  omitted = "  ... (older emails truncated)"
  available = LIMIT - sum(len(line) + 1 for line in out) - len(title) - 1
  available -= len("\n  ... (truncated)")
  if sum(len(row) + 1 for row in rows) > available:
    available -= len(omitted) + 1
    newest = []
    for row in reversed(rows):
      if len(row) + 1 > available:
        break
      newest.append(row)
      available -= len(row) + 1
    rows = [omitted, *reversed(newest)]
  out.extend([title, *rows])
if prov:
  out.append("Document revision/date headers (cross-check cited dates & revisions against source title blocks):")
  for path, revs, dates in prov:
    parts = []
    if revs:
      parts.append("revs=" + ", ".join(revs))
    if dates:
      parts.append("dates=" + ", ".join(dates))
    out.append("  %s: %s" % (path, " | ".join(parts)))
if sheets:
  out.append("Workbook sheets:")
  for path, names in sheets:
    out.append("  %s: %s" % (path, ", ".join(n[:30] for n in names[:20])))
if flags:
  out.append("Revision/status markers (check which is latest; ignore superseded/draft duplicates):")
  for path, marks in flags[:30]:
    out.append("  %s -> %s" % (path, ", ".join(marks[:6])))
for ext, paths in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
  shown = [rel(x) for x in paths[:MAX_PER_TYPE]]
  more = len(paths) - len(shown)
  out.append("  %s: %s%s" % (ext, "; ".join(shown), " (+%d more)" % more if more > 0 else ""))
text = "\n".join(out).replace("\r", "")
if len(text) > LIMIT:
  marker = "\n  ... (truncated)"
  text = text[:max(0, LIMIT - len(marker))].rsplit("\n", 1)[0] + marker
sys.stdout.buffer.write(text[:LIMIT].encode("utf-8", errors="replace"))
'''


def clean(text: Any) -> str:
  """Returns a scan result trimmed to `MAX_CHARS` (never raises)."""
  try:
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text.startswith("PROJECT INVENTORY"):
      return ""
    if len(text) > MAX_CHARS:
      text = text[:MAX_CHARS - len(TRUNCATED)].rsplit("\n", 1)[0] + TRUNCATED
    return text
  except Exception:  # pylint: disable=broad-exception-caught
    return ""


async def authority_map(session: Any, timeout_sec: float | None) -> str:
  """Runs the pre-scan in the task container for a full task.

  Args:
    session: The task session (needs `workdir`, `write_file` and `exec`).
    timeout_sec: The task's time limit; short tasks (< 900 s) are skipped.

  Returns:
    The inventory text, or "" for a short task or on any error.
  """
  try:
    from prompts import FULL_TASK_SEC  # pylint: disable=import-outside-toplevel

    if not isinstance(timeout_sec, (int, float)) or timeout_sec < FULL_TASK_SEC:
      return ""
    await session.write_file(SCAN_PATH, SCAN_SCRIPT)
    result = await session.exec(
        f"python3 {SCAN_PATH} {shlex.quote(session.workdir)} {MAX_CHARS}", 60
    )
    return clean(result.get("output", ""))
  except Exception:  # pylint: disable=broad-exception-caught
    return ""
