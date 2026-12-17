"""Independent engineering checks embedded in the task-container gate."""
import csv
import io
import json
import math
import re
import time
import zipfile
from collections import Counter
from pathlib import Path

ARCHIVE_DEPTH, ARCHIVE_MEMBER_BYTES = 2, 50 * 1024 * 1024
# Cumulative per traversal, shared by every archive and nested archive.
ARCHIVE_TOTAL_BYTES, ARCHIVE_TOTAL_MEMBERS = 50 * 1024 * 1024, 500
RECALC_TOTAL_SEC, RECALC_CALL_SEC = 25.0, 6.0
REPORT_LIMIT_BYTES, REPORT_LINE_CHARS = 85_000, 400
# Shorter than any cut line, so full, grouped and parsed lines share a key.
KEY_MESSAGE_CHARS = 150
GROUP_SUFFIX = re.compile(r" \[\+(\d+) more like this\]$")
SOURCE_SUFFIXES = {".ply", ".dxf", ".ifc", ".pdf", ".dwg", ".csv"}
MAX_REGISTER_FINDINGS = 12


def tag_defect(path, message):
  """Prefixes the path, keeping an advisory tag at the start of the line."""
  if message.startswith("[advisory] "):
    return f"[advisory] {path}: {message[11:]}"
  return f"{path}: {message}"


def defect_key(line):
  """Stable category+path identity: embedded counts and sample lists are ignored."""
  path, found, message = GROUP_SUFFIX.sub("", line).partition(": ")
  if not found:
    path, message = "", path
  message = re.sub(r"pairs: \[.*", "pairs", message)
  message = re.sub(r"(Excel error|NaN/Inf value) .*? in ", r"\1 in ", message)
  # A rewritten IFC renumbers its STEP ids; the exception text varies with them.
  message = re.sub(r"#\d+", "#", message)
  message = re.sub(r"(no tessellatable Body) \(.*", r"\1", message)
  # Digits inside names, cell references and paths stay significant.
  message = re.sub(r"(?<![\w./#!$])-?\d+(?:\.\d+)?(?:e[+-]?\d+)?(?![\w/])(?!\.\w)", "#", message)
  return path, message[:KEY_MESSAGE_CHARS]


def defect_identities(lines):
  """Counts defects per identity, expanding grouped report lines."""
  found = Counter()
  for line in lines:
    extra = GROUP_SUFFIX.search(line)
    found[defect_key(line)] += 1 + (int(extra[1]) if extra else 0)
  return found


def gate_report(checked, complete, checked_paths, defects, fields, unmeasured=(), fields_complete=True):
  """Serializes the gate report within REPORT_LIMIT_BYTES (json.dumps output is ASCII)."""
  report = {"checked": checked, "complete": complete, "checked_paths": checked_paths, "defects": defects,
            "hard_total": sum(not d.startswith("[advisory]") for d in defects),
            "truncated": False, "identities_complete": True}
  extras = {"populated_fields": fields, "unmeasured": list(unmeasured)[:50],
            "fields_complete": fields_complete and len(unmeasured) <= 50}
  full = json.dumps({**report, **extras})
  if len(full) <= REPORT_LIMIT_BYTES:
    return full
  # Truncated output fails the whole gate, so the field map yields to the report.
  omitted = {"fields_complete": False}
  plain = json.dumps({**report, **omitted})
  if len(plain) <= REPORT_LIMIT_BYTES:
    return plain
  groups = {}
  for line in defects:
    groups.setdefault((line.startswith("[advisory]"), defect_key(line)), []).append(line)
  shown = list(checked_paths)
  report.update(truncated=True, defects=[], checked_paths=shown)
  # Paths are what rollback compares; drop them only if they alone overflow.
  while shown and len(json.dumps({**report, **omitted})) > REPORT_LIMIT_BYTES - 8_000:
    del shown[-max(1, len(shown) // 20):]
    report["complete"] = False
  size = len(json.dumps({**report, **omitted}))
  # Hard defects first, so advisories are the first to be dropped.
  for (advisory, _), lines in sorted(groups.items(), key=lambda item: item[0][0]):
    line = lines[0][:REPORT_LINE_CHARS]
    if len(lines) > 1:
      line += f" [+{len(lines) - 1} more like this]"
    cost = len(json.dumps(line)) + 2
    if size + cost > REPORT_LIMIT_BYTES:
      if not advisory:
        report["identities_complete"] = False
      continue
    size += cost
    report["defects"].append(line)
  full = json.dumps({**report, **extras})
  return full if len(full) <= REPORT_LIMIT_BYTES else json.dumps({**report, **omitted})


def numeric(value):
  try:
    number = float(value)
    return number if math.isfinite(number) else None
  except (ValueError, TypeError):
    return None


def operation(label):
  match = re.fullmatch(r"(total|sum|maximum|max|minimum|min|governing)(?:[ _]+(.+))?", str(label).strip(), re.I)
  if match:
    return match[1].lower(), (match[2] or "").lower()
  return "", ""


def table_audit(tables, summaries):
  findings = []
  for source, label, field, value, *position in summaries:
    kind, _ = operation(label)
    candidates = []
    for origin, rows in tables:
      # A total row sums the item rows above it, not derived rows listed after it.
      if origin == source and position and position[0]:
        rows = rows[:position[0]]
      values = [numeric(row.get(field)) for row in rows]
      if values and all(v is not None for v in values):
        candidates.append((origin, values))
    local = [item for item in candidates if item[0] == source]
    matches = local or candidates
    if len(matches) != 1:
      continue
    origin, values = matches[0]
    expected = (sum if kind in ("sum", "total") else min if kind.startswith("min") else max)(values)
    if not math.isclose(value, expected, rel_tol=.01, abs_tol=1e-9):
      findings.append(f"{source}: {label} {field}={value:g}, expected {expected:g} from {origin}")
  return findings


def spatial_pairs(boxes):
  samples, count = [], 0
  for index, (name, low, high) in enumerate(boxes):
    for other, start, end in boxes[:index]:
      if all(a <= d and c <= b for a, b, c, d in zip(low, high, start, end)):
        count += 1
        if len(samples) < 5:
          samples.append(f"{other}/{name}")
  return count, samples


def layout_audit(data):
  try:
    from shapely.geometry import shape
  except ImportError:
    return []
  roads, buildings = [], []
  for feature in data.get("features", []):
    label = str(feature.get("properties", {})).lower()
    group = roads if re.search(r"\b(road|corridor)\b", label) else buildings if "building" in label else None
    geometry = feature.get("geometry") or {}
    if group is not None and geometry.get("type") in ("Polygon", "MultiPolygon"):
      group.append(shape(geometry))
  count = sum(a.intersection(b).area > 0 for a in roads for b in buildings)
  return [f"{count} road/corridor and building polygon intersections"] if count else []


def expand_deliverables(paths, problems=None):
  """Yield (label, path_or_None, bytes_or_None) with archives unpacked in memory.

  A member that cannot be read or does not fit the shared traversal budget is
  appended to `problems` as (label, message, is_defect); the others continue.
  """
  problems = [] if problems is None else problems
  left = [ARCHIVE_TOTAL_BYTES, ARCHIVE_TOTAL_MEMBERS]

  def unpack(label, data, depth):
    try:
      archive = zipfile.ZipFile(io.BytesIO(data) if isinstance(data, bytes) else data)
    except Exception:
      return
    skipped = 0
    for info in archive.infolist():
      if info.is_dir():
        continue
      name = Path(label) / info.filename
      if info.file_size > min(ARCHIVE_MEMBER_BYTES, left[0]) or left[1] <= 0:
        skipped += 1
        continue
      left[0] -= info.file_size
      left[1] -= 1
      try:
        member = archive.read(info)
      except Exception as e:
        problems.append((str(name), f"archive member is unreadable ({e})", True))
        continue
      if name.suffix.lower() == ".zip" and depth < ARCHIVE_DEPTH:
        yield from unpack(str(name), member, depth + 1)
      else:
        yield name, None, member
    if skipped:
      problems.append((label, f"{skipped} archive members exceed the audit budget and were not audited", False))

  for path in sorted(map(Path, paths)):
    if path.suffix.lower() == ".zip":
      yield from unpack(str(path), str(path), 1)
    else:
      yield path, path, None


MAX_FIELD_BYTES, MAX_FILE_TABLES = 30_000, 40
UNFILLED = re.compile(r"(?i)\s*(?:[-+]?(?:nan|inf|infinity)|#(?:ref!|div/0!|value!|name\?|n/a|num!|null!))?\s*")


def filled(value):
  """0 and False are data; blanks, NaN/Inf and spreadsheet error tokens are not."""
  if value is None:
    return False
  if isinstance(value, float):
    return math.isfinite(value)
  return not (isinstance(value, str) and UNFILLED.fullmatch(value))


def count_records(records):
  """[rows, populated fields, widest row] for an iterable of flat records."""
  rows = total = widest = 0
  for index, record in enumerate(records, 1):
    values = list(record)
    if values:
      rows = index
    count = sum(map(filled, values))
    total += count
    widest = max(widest, count)
  return [rows, total, widest]


def count_tree(node, stats):
  """Adds a JSON subtree to `stats`; every object and scalar list item is a row."""
  if isinstance(node, dict):
    stats[0] += 1
    leaves = [v for v in node.values() if not isinstance(v, (dict, list))]
    children = [v for v in node.values() if isinstance(v, (dict, list))]
  elif isinstance(node, list):
    leaves = [v for v in node if not isinstance(v, (dict, list))]
    children = [v for v in node if isinstance(v, (dict, list))]
    stats[0] += len(leaves)
  else:
    leaves, children = [node], []
  count = sum(map(filled, leaves))
  stats[1] += count
  stats[2] = max(stats[2], min(count, 1) if isinstance(node, list) else count)
  for child in children:
    count_tree(child, stats)


def file_tables(suffix, source, data):
  if suffix == ".xlsx":
    import openpyxl
    book = openpyxl.load_workbook(io.BytesIO(data) if data is not None else source, read_only=True)
    try:
      # Formulas are read as text, so replacing a value with a formula keeps it filled.
      return {sheet.title: count_records(
          [] if all(v is None for v in row) else row for row in sheet.values) for sheet in book}
    finally:
      book.close()
  content = (data if data is not None else source.read_bytes()).decode("utf-8-sig", "replace")
  if suffix == ".csv":
    return {"": count_records(csv.reader(io.StringIO(content, newline="")))}
  doc = json.loads(content)
  tables = {}
  items = doc.items() if isinstance(doc, dict) else [("", doc)]
  for key, value in items:
    name = str(key)[:80] if isinstance(value, (dict, list)) else ""
    count_tree(value, tables.setdefault(name, [0, 0, 0]))
  return tables


def populated_fields(paths, gaps=None):
  """Per file (and zip member), per sheet or top-level key: how much data is filled in.

  `gaps` collects files that exist but were not measured, so that they are not
  mistaken for files a repair removed.
  """
  result, used, problems = {}, 0, []
  gaps = [] if gaps is None else gaps
  for path, source, data in expand_deliverables(paths, problems):
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".json", ".geojson", ".xlsx"):
      continue
    try:
      tables = file_tables(suffix, source, data)
    except Exception:
      gaps.append(str(path))
      continue
    if len(tables) > MAX_FILE_TABLES:
      rows, total, widest = zip(*tables.values())
      tables = {"": [sum(rows), sum(total), max(widest)]}
    size = len(json.dumps({str(path): tables}))
    if used + size > MAX_FIELD_BYTES:
      gaps.append(str(path))
      continue
    used += size
    result[str(path)] = tables
  for label, _, is_defect in problems:
    # None marks an unknown set of skipped members.
    gaps.append(label if is_defect else None)
  return result


def workbook_rows(path, findings, label=None):
  try:
    import openpyxl
  except ImportError:
    return
  label = label or path
  book = openpyxl.load_workbook(path, read_only=True)
  try:
    for sheet in book:
      rows = list(sheet.values)
      for series in (rows, zip(*rows)):
        for line in series:
          for a, b, c in zip(line, line[1:], line[2:]):
            if all(isinstance(f, str) and f.startswith("=") for f in (a, c)) and numeric(b) is not None:
              findings.append(f"{label}/{sheet.title}: hardcoded {b} between formulas")
          if line and re.search(r"%|percent", str(line[0]), re.I):
            numbers = [v for v in map(numeric, line[1:]) if v is not None]
            if any(0 < v < 1 for v in numbers) and any(v > 1 for v in numbers):
              findings.append(f"{label}/{sheet.title}: mixed fraction/percent scales near {line[0]}")
      yield rows
  finally:
    book.close()


def engineering_audit(paths, root):
  findings, tables, summaries, citations = [], [], [], []
  register = False

  def add_rows(path, rows):
    nonlocal register
    items = []
    for row in rows:
      if not isinstance(row, dict):
        continue
      row = {str(k).lower().strip(): v for k, v in row.items()}
      register |= any(re.search(r"requirement|compliance", key) for key in row)
      labels = [str(v) for v in row.values() if operation(v)[0]]
      if labels:
        for k, v in row.items():
          if numeric(v) is not None:
            summaries.append((path, labels[0], k, numeric(v), len(items)))
      else:
        items.append(row)
    if items:
      tables.append((path, items))

  delivered, problems = set(), []
  recalc_deadline = time.monotonic() + RECALC_TOTAL_SEC
  for path, source, data in expand_deliverables(paths, problems):
    delivered.add(path.name.lower())
    try:
      ext = path.suffix.lower()
      if ext in (".csv", ".json", ".xlsx"):
        register |= bool(re.search(r"register|compliance|requirements", path.stem, re.I))
      if ext == ".xlsx":
        book = io.BytesIO(data) if data is not None else source
        for rows in workbook_rows(book, findings, path):
          citations.extend(str(row).lower() for row in rows)
          if rows:
            add_rows(path, (dict(zip(rows[0], row)) for row in rows[1:]))
        if data is not None:
          book.seek(0)
        findings.extend(recalculation_probe(book, path, recalc_deadline))
      elif ext in (".json", ".geojson", ".csv", ".md", ".txt"):
        content = (data.decode("utf-8-sig", "replace") if data is not None
                   else path.read_text(encoding="utf-8-sig", errors="replace"))
        citations.append(content.lower())
        if ext == ".csv":
          add_rows(path, csv.DictReader(io.StringIO(content)))
        elif ext in (".json", ".geojson"):
          doc = json.loads(content)
          if isinstance(doc, list):
            add_rows(path, doc)
          elif isinstance(doc, dict):
            findings.extend(f"{path}: {msg}" for msg in layout_audit(doc))
            fields = set()
            for rows in doc.values():
              if isinstance(rows, list):
                add_rows(path, rows)
                for row in rows:
                  if isinstance(row, dict):
                    fields.update(str(k).lower() for k,v in row.items() if numeric(v) is not None)
            for key, value in doc.items():
              kind, field = operation(key)
              if kind and numeric(value) is not None:
                summaries.append((path, key, field or (next(iter(fields)) if len(fields)==1 else "value"), numeric(value)))
    except Exception:
      continue
  for label, message, is_defect in problems:
    findings.append(f"{label}: {message}" if is_defect else f"[advisory] {label}: {message}")
  if register:
    squash = lambda text: re.sub(r"[^a-z0-9]", "", text.lower())
    corpus = squash("\n".join(citations))
    checked = {p.resolve() for p in map(Path, paths) if p.is_file()}
    uncited = []
    for source in sorted(Path(root).rglob("*")):
      parts = source.relative_to(root).parts
      relative = "/".join(parts)
      name = source.name.lower()
      if (source.suffix.lower() in SOURCE_SUFFIXES and name not in delivered and source.resolve() not in checked
          and "output" not in {part.lower() for part in parts[:-1]}
          and not re.search(r"superseded|obsolete", relative, re.I)
          and not any(re.search(r"archive|library|reference|standards", part, re.I) for part in parts[:-1])
          and squash(source.name) not in corpus
          and not (len(squash(source.stem)) >= 4 and squash(source.stem) in corpus)):
        uncited.append(source.name)
    findings.extend(f"[advisory] register: no filename citation found for {name}" for name in uncited[:MAX_REGISTER_FINDINGS])
    if len(uncited) > MAX_REGISTER_FINDINGS:
      findings.append(f"[advisory] register: {len(uncited) - MAX_REGISTER_FINDINGS} more input files have no filename citation")
  return findings + table_audit(tables, summaries)
def recalculation_probe(path, label=None, deadline=None):
  """Exercise one simple same-sheet arithmetic dependency in private copies."""
  import shutil
  import subprocess
  import tempfile
  if deadline is None:
    deadline = time.monotonic() + RECALC_TOTAL_SEC
  if not shutil.which("soffice") or deadline - time.monotonic() <= 0:
    return []
  import openpyxl
  label = label or path
  book = openpyxl.load_workbook(path)
  try:
    for sheet in book:
      for row in sheet.values:
        # Only exercise a demonstrably input-dependent arithmetic formula.
        if not any(isinstance(v, str) and v.startswith("=") for v in row):
          continue
        break
      else:
        continue
      for row in sheet:
        for cell in row:
          match = re.fullmatch(r"=\$?([A-Z]+)\$?(\d+)(?:\s*([+*/-])\s*(\d+(?:\.\d+)?))?", str(cell.value))
          if not match or (match[3] in ("*", "/") and float(match[4]) == 0):
            continue
          source = sheet[match[1] + match[2]]
          if type(source.value) not in (int, float):
            continue
          with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            out = root / "converted"
            out.mkdir()
            outputs = []
            for i in range(2):
              remaining = deadline - time.monotonic()
              if remaining <= 0:
                return []
              probe = root / f"probe{i}.xlsx"
              book.save(probe)
              subprocess.run(["soffice", "-env:UserInstallation=" + (root/"profile").as_uri(),
                              "--headless", "--convert-to", "xlsx", "--outdir", str(out), str(probe)],
                             check=True, timeout=min(RECALC_CALL_SEC, remaining), capture_output=True)
              cached = openpyxl.load_workbook(out/probe.name, data_only=True, read_only=True)
              try:
                outputs.append(cached[sheet.title][cell.coordinate].value)
              finally:
                cached.close()
              source.value += max(1, abs(source.value)/10)
            # A missing, text or non-finite cache proves nothing about the formula.
            if all(type(v) in (int, float) and math.isfinite(v) for v in outputs) and outputs[0] == outputs[1]:
              return [f"{label}/{sheet.title}!{cell.coordinate}: recalculation unchanged after perturbing {source.coordinate}"]
            return []
  finally:
    book.close()
  return []


def scale_warning(low, high, limits):
  ratios = []
  for axis, a, b in zip("xyz", low, high):
    if axis in limits:
      start, end = limits[axis]
      if end > start and b > a:
        ratios.append((b-a)/(end-start))
  return len(ratios) >= 2 and (all(800 < r < 1250 for r in ratios)
                                or all(800 < 1/r < 1250 for r in ratios))
