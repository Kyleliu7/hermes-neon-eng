"""Standalone, bounded source inventory and register review inside the task."""
import csv
import io
import json
import os
from pathlib import Path
import re
import sys
import zipfile


LIMIT = 8 << 20
MAX_SOURCES, MAX_PER_SOURCE, MAX_TOTAL = 80, 30, 320
INDEX = Path("/tmp/source_clauses.jsonl")
GAPS = Path("/tmp/register_gaps.jsonl")
RULE = re.compile(
    r"\b(?:shall|must|required|minimum|maximum|at least|at most|only|"
    r"prohibited|governing|not exceed|permitted|design for|use|provide|"
    r"supersedes|allowable|limit|capacity|spacing|loads?)\b|[≤≥=]|"
    r"\d\s*(?:%|kN|kip|psf|ksi|MPa|mm|ft\b)", re.I)
HEADING = re.compile(r"^(?:§\s*|(?:sec(?:tion)?\.?|clause)\s*)?(\d{1,3}(?:\.\d+)*)[.)]?\s+[A-Z]")
DIRECTIVE = re.compile(r"\b(?:shall|must|required|minimum|maximum|at least|at most|"
                       r"prohibited|not exceed|permitted|allowable|provide|limit)\b|[≤≥]", re.I)
FORMATS = {".pdf", ".docx", ".xlsx", ".md", ".txt", ".csv", ".eml", ".dxf"}


def walk(root):
  for folder, dirs, files in os.walk(root):
    dirs[:] = sorted(d for d in dirs if not d.startswith(".") and
                     d not in {"node_modules", "site-packages", "__pycache__"})
    for name in sorted(files):
      path = Path(folder, name)
      if not name.startswith(".") and not path.is_symlink():
        yield path


def bounded_zip(z):
  if sum(i.file_size for i in z.infolist()) > 4 * LIMIT:
    raise ValueError("expanded size limit")


def sheet_rows(data):
  import openpyxl
  with zipfile.ZipFile(data) as z:
    bounded_zip(z)
  book = openpyxl.load_workbook(data, read_only=True, data_only=True)
  try:
    for sheet in book.worksheets[:12]:
      for n, row in enumerate(sheet.iter_rows(values_only=True, max_col=32), 1):
        if n > 1500:
          raise ValueError("row limit")
        yield f"{sheet.title}:{n}", [str(v).strip() if v is not None else "" for v in row]
  finally:
    book.close()


def blocks(path, flags):
  ext = path.suffix.lower()
  if ext == ".pdf":
    try:
      import pymupdf as fitz
    except ImportError:
      import fitz
    with fitz.open(path) as pdf:
      if len(pdf) > 20:
        flags.append("page limit")
      for n in range(min(len(pdf), 20)):
        text = pdf[n].get_text()
        if not text.strip():
          flags.append(f"no text p{n+1}")
        # Keep the numeric limit when a sentence wraps onto the next PDF line.
        yield f"p{n+1}", re.sub(r"(?<=[a-z,])\n(?=[a-z0-9])", " ", text)
    return
  if path.stat().st_size > LIMIT:
    raise ValueError("size limit")
  if ext == ".xlsx":
    for loc, row in sheet_rows(path):
      yield loc, " | ".join(x for x in row if x)
  elif ext == ".docx":
    import xml.etree.ElementTree as ET
    with zipfile.ZipFile(path) as z:
      bounded_zip(z)
      doc = ET.fromstring(z.read("word/document.xml"))
      yield "body", "\n".join("".join(t.text or "" for t in p.iterfind(".//{*}t"))
                              for p in doc.iterfind(".//{*}p"))
  elif ext == ".eml":
    import email.policy
    from email.parser import BytesParser
    msg = BytesParser(policy=email.policy.default).parsebytes(path.read_bytes())
    yield "email", msg.get_body(preferencelist=("plain",)).get_content()
  else:
    yield "text", path.read_text(encoding="utf-8-sig", errors="replace")


def extract(root, index=INDEX):
  sources, flags, buckets = [], {}, []
  for n, path in enumerate(walk(root)):
    if n >= 1500:
      flags["scan"] = ["file limit"]
      break
    if path.suffix.lower() in FORMATS and not {"output", "templates"}.intersection(path.relative_to(root).parts):
      sources.append(path)
  sources.sort(key=lambda p: (p.stat().st_size, str(p)))
  if len(sources) > MAX_SOURCES:
    flags["scan"] = ["source limit"]
  for path in sources[:MAX_SOURCES]:
    name = path.relative_to(root).as_posix()
    warnings, candidates = [], []
    section = ""
    try:
      for loc, block in blocks(path, warnings):
        for n, line in enumerate(block.splitlines(), 1):
          line = " ".join(line.split())
          heading = HEADING.match(line)
          if heading:
            section = heading[1]
          if len(line) < 8 or not (heading or RULE.search(line)):
            continue
          candidates.append(dict(source=name, location=f"{loc}:{n}", section=section,
                                 excerpt=line[:350], check_revision=bool(
                                     re.search("superseded|obsolete|draft|archive", name, re.I))))
          if len(candidates) >= MAX_PER_SOURCE:
            warnings.append("clause limit")
            break
        if len(candidates) >= MAX_PER_SOURCE:
          break
    except Exception as exc:
      warnings.append("unreadable: " + type(exc).__name__)
    if not candidates:
      warnings.append("no matches")
    if warnings:
      flags[name] = warnings
    buckets.append(candidates)
  # Interleave sources so a long reference manual cannot crowd out short RFIs.
  rows = [b[i] for i in range(MAX_PER_SOURCE) for b in buckets if i < len(b)]
  if len(rows) > MAX_TOTAL:
    flags["total"] = ["clause limit"]
  rows = rows[:MAX_TOTAL]
  with index.open("w", encoding="utf8") as out:
    for i, row in enumerate(rows, 1):
      out.write(json.dumps(dict(id=i, **row), ensure_ascii=False) + "\n")
    out.write(json.dumps({"scan_flags": flags}) + "\n")
  return dict(sources=len(buckets), candidates=len(rows), flagged=len(flags))


def read_register(path, target):
  if path.suffix.lower() == ".zip":
    with zipfile.ZipFile(path) as z:
      members = [i for i in z.infolist() if Path(i.filename).name.lower() == target]
      if len(members) != 1 or members[0].file_size > LIMIT:
        raise ValueError("missing, ambiguous or oversized register")
      data = z.read(members[0])
  else:
    if path.stat().st_size > LIMIT:
      raise ValueError("oversized register")
    data = path.read_bytes()
  if target.endswith(".xlsx"):
    rows = sheet_rows(io.BytesIO(data))
  else:
    rows = enumerate(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
  doc = clause = None
  result = []
  for _, cells in rows:
    names = [c.lower().strip() for c in cells]
    if "document" in names and "clause" in names:
      doc, clause = names.index("document"), names.index("clause")
    elif doc is not None and len(cells) > max(doc, clause) and cells[doc] and cells[clause]:
      result.append((cells[doc], cells[clause], " ".join(cells)))
  if doc is None:
    raise ValueError("unsupported register headers")
  return result


def cited(candidate, rows):
  stem = Path(candidate["source"]).stem
  key = re.split(r"[_ ]", stem)[0]
  section = candidate["section"]
  terms = set(re.findall(r"[a-z]{5,}|\d+\.\d+", candidate["excerpt"].lower()))
  for document, clause, text in rows:
    if not re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", document.replace("_", " "), re.I):
      continue
    if section and not re.search(r"(?<![\d.])" + re.escape(section) + r"(?!\d)", re.sub(r"(?i)sec\.", "Sec ", clause)):
      continue
    if terms.intersection(re.findall(r"[a-z]{5,}|\d+\.\d+", text.lower())):
      return True
  return False


def review(root, target, outputs, index=INDEX, gaps=GAPS):
  files = [Path(p) for p in outputs if Path(p).is_file() and
           (p.lower().endswith(".zip") or Path(p).name.lower() == target)]
  if not files:
    for n, p in enumerate(walk(root)):
      if n >= 1500:
        break
      if p.name.lower() in {target, "submission.zip"} and "output" in p.parts:
        files.append(p)
  if len(files) != 1:
    return {"status": "missing or ambiguous output"}
  try:
    rows = read_register(files[0], target)
    candidates = [json.loads(line) for line in index.read_text(encoding="utf8").splitlines()]
    # A citation is only a hint. Focus follow-up on explicit obligations,
    # never recommend registering archival material solely to raise recall.
    missing = [c for c in candidates if "id" in c and not c["check_revision"]
               and DIRECTIVE.search(c["excerpt"]) and not cited(c, rows)]
    missing = [c for c in missing if "library" not in Path(c["source"]).parts
               and Path(c["source"]).name.lower() != "task.md"]
    missing.sort(key=lambda c: (not c["section"], c["source"], c["id"]))
    gaps.write_text("".join(json.dumps(c) + "\n" for c in missing), encoding="utf8")
    return dict(status="reviewed", rows=len(rows), possible_gaps=len(missing))
  except Exception as exc:
    return {"status": "unreadable register or index: " + type(exc).__name__}


if __name__ == "__main__":
  root = Path(sys.argv[1])
  result = extract(root) if len(sys.argv) == 2 else review(root, sys.argv[2], sys.argv[3:])
  print("REGISTER_RESULT " + json.dumps(result))
