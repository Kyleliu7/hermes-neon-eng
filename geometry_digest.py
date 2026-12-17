"""Streaming text geometry readers for the task-container inventory."""
import csv
import math
import re
from collections import Counter


def coordinate_bounds(rows, axes):
  limits = {key: [math.inf, -math.inf] for key in axes}
  count = 0
  for row in rows:
    count += 1
    for key, index in axes.items():
      try:
        value = float(row[index])
      except (ValueError, IndexError):
        continue
      if math.isfinite(value):
        limits[key] = [min(limits[key][0], value), max(limits[key][1], value)]
  return count, {key: pair for key, pair in limits.items() if pair[0] <= pair[1]}


def geometry_summary(path, capture=None):
  ext = str(path).lower().rsplit(".", 1)[-1]
  if ext not in {"ply", "csv", "ifc", "dxf"}:
    return ""
  with open(path, encoding="utf-8-sig", errors="replace", newline="") as source:
    if ext == "csv":
      rows = csv.reader(source)
      headers = next(rows, [])
      axes = {h: i for i, h in enumerate(headers) if re.fullmatch(
          r"(x|y|z|easting|northing|elev(?:ation)?|longitude|latitude)(?:[ _(].*)?", h.strip(), re.I)}
      if axes:
        count, limits = coordinate_bounds(rows, axes)
        if limits:
          if capture is not None:
            aliases = {"easting":"x", "northing":"y", "elevation":"z", "elev":"z"}
            for h, pair in limits.items():
              key = re.split(r"[ _(]", h.lower().strip())[0]
              capture[aliases.get(key, key)] = pair
          return f"{count} rows; headers={headers[:30]}; bounds={limits}"
    if ext == "ply":
      import itertools
      elements, props = {}, []
      element = encoding = ""
      for line in itertools.islice(source, 2048):
        fields = line.split()
        if fields[:1] == ["format"]:
          encoding = fields[1]
        elif fields[:1] == ["element"]:
          element = fields[1]
          elements[element] = int(fields[2])
        elif fields[:1] == ["property"] and element == "vertex":
          props.append(fields[-1])
        elif fields == ["end_header"]:
          break
      else:
        return ""
      summary = f"{encoding} elements={elements}"
      if encoding == "ascii" and next(iter(elements), "") == "vertex":
        axes = {k: props.index(k) for k in "xyz" if k in props}
        _, limits = coordinate_bounds((s.split() for s in itertools.islice(source, elements["vertex"])), axes)
        if capture is not None:
          capture.update(limits)
        summary += f" bounds={limits}"
      return summary
    if ext == "ifc":
      counts, units, assigned = Counter(), {}, set()
      for line in source:
        for ident, kind, args in re.findall(r"#(\d+)\s*=\s*(IFC\w+)\s*\(([^;]*)\);", line.upper()):
          counts[kind] += 1
          if kind == "IFCUNITASSIGNMENT":
            assigned.update(re.findall(r"#(\d+)", args))
          if ".LENGTHUNIT." in args:
            units[ident] = args
      return f"length units={[units[i] for i in sorted(assigned & units.keys())]}; classes={counts.most_common(8)}"
    if ext == "dxf":
      counts, inserts = Counter(), Counter()
      section = kind = layer = name = units = ""
      want_units = False
      def record():
        if section == "ENTITIES" and kind not in ("SECTION", "ENDSEC", ""):
          counts[layer or "0", kind] += 1
          if kind == "INSERT":
            inserts[name] += 1
      for code, value in zip(source, source):
        code, value = code.strip(), value.strip()
        if code == "0":
          record()
          kind, layer, name = value, "", ""
          if kind == "ENDSEC":
            section = ""
        elif code == "2":
          if kind == "SECTION":
            section = value
          else:
            name = value
        elif code == "8":
          layer = value
        elif code == "9":
          want_units = value == "$INSUNITS"
        elif code == "70" and want_units:
          units, want_units = value, False
      record()
      return f"$INSUNITS={units or 'undeclared'}; layer/type={counts.most_common(12)}; INSERT={inserts.most_common(8)}"
  return ""
