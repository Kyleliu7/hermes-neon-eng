"""Independent engineering checks embedded in the task-container gate."""
import csv
import io
import json
import math
import re
import zipfile
from pathlib import Path

ARCHIVE_DEPTH, ARCHIVE_MEMBER_BYTES = 2, 50 * 1024 * 1024
SOURCE_SUFFIXES = {".ply", ".dxf", ".ifc", ".pdf", ".dwg", ".csv"}
MAX_REGISTER_FINDINGS = 12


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


def expand_deliverables(paths):
  """Yield (label, path_or_None, bytes_or_None) with archives unpacked in memory."""
  def unpack(label, data, depth):
    try:
      archive = zipfile.ZipFile(io.BytesIO(data) if isinstance(data, bytes) else data)
    except Exception:
      return
    for info in archive.infolist():
      if info.is_dir() or info.file_size > ARCHIVE_MEMBER_BYTES:
        continue
      name = Path(label) / info.filename
      member = archive.read(info)
      if name.suffix.lower() == ".zip" and depth < ARCHIVE_DEPTH:
        yield from unpack(str(name), member, depth + 1)
      else:
        yield name, None, member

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


def populated_fields(paths):
  """Per file (and zip member), per sheet or top-level key: how much data is filled in."""
  result, used = {}, 0
  for path, source, data in expand_deliverables(paths):
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".json", ".geojson", ".xlsx"):
      continue
    try:
      tables = file_tables(suffix, source, data)
    except Exception:
      continue
    if len(tables) > MAX_FILE_TABLES:
      rows, total, widest = zip(*tables.values())
      tables = {"": [sum(rows), sum(total), max(widest)]}
    size = len(json.dumps({str(path): tables}))
    if used + size > MAX_FIELD_BYTES:
      continue
    used += size
    result[str(path)] = tables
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

  delivered = set()
  for path, source, data in expand_deliverables(paths):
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
        findings.extend(recalculation_probe(book, path))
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
def recalculation_probe(path, label=None):
  """Exercise one simple same-sheet arithmetic dependency in private copies."""
  import shutil
  import subprocess
  import tempfile
  if not shutil.which("soffice"):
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
              probe = root / f"probe{i}.xlsx"
              book.save(probe)
              subprocess.run(["soffice", "-env:UserInstallation=" + (root/"profile").as_uri(),
                              "--headless", "--convert-to", "xlsx", "--outdir", str(out), str(probe)],
                             check=True, timeout=6, capture_output=True)
              cached = openpyxl.load_workbook(out/probe.name, data_only=True, read_only=True)
              try:
                outputs.append(cached[sheet.title][cell.coordinate].value)
              finally:
                cached.close()
              source.value += max(1, abs(source.value)/10)
            if outputs[0] == outputs[1]:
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
