"""Workspace isolation for the best-of-2 candidate tournament (v5).

A stdlib-only script (`TOURNEY_SCRIPT`) runs inside the task container through
the session. It never snapshots input folders: `baseline` records
`(path, mtime, size)` of every pre-existing file in `/output` and the workdir
(plus a copy of small ones, so a modified original can be put back);
`archive` copies only new or modified files into `/tmp/cand_N` and then removes
them so the next candidate starts clean; `restore` copies a candidate back.
Nothing here raises: a failure returns False / -1 and the caller falls back to
the single-candidate flow.
"""

import asyncio
import json
import shlex

SCRIPT_PATH = "/tmp/_tournament.py"
MANIFEST_PATH = "/tmp/_baseline_manifest.json"
CAND_DIRS = {1: "/tmp/cand_1", 2: "/tmp/cand_2"}
# pre-repair copy of the workspace files (see `checkpoint_workspace`)
CHECKPOINT_DIR = "/tmp/_repair_checkpoint"

TOURNEY_SCRIPT = r'''
import json, os, shutil, sys

cmd, workdir, cand = sys.argv[1], sys.argv[2], sys.argv[3]
flag = sys.argv[4] if len(sys.argv) > 4 else ""
TMP = os.environ.get("TOURNEY_TMP", "/tmp")  # overridable for offline tests
OUT = os.environ.get("TOURNEY_OUT", "/output")
MANIFEST = os.path.join(TMP, "_baseline_manifest.json")
BACKUP = os.path.join(TMP, "_baseline_files")
SKIP = {"node_modules", "__pycache__", "site-packages"}
MAX_FILES, SMALL, BACKUP_TOTAL, MAX_COPY = 50000, 5 * 1024 * 1024, 100 * 1024 * 1024, 300 * 1024 * 1024
EXTRA = (os.path.join(TMP, "spec_suite.py"), os.path.join(TMP, "constraints.md"))
roots = [OUT] + ([workdir] if workdir not in ("", "/") else [])


def walk():
  seen, n = set(), 0
  for root in roots:
    if not os.path.isdir(root):
      continue
    for d, dirs, files in os.walk(root):
      dirs[:] = [x for x in dirs if not x.startswith(".") and x not in SKIP
                 and os.path.join(d, x) != TMP]
      for f in files:
        p = os.path.join(d, f)
        if p in seen or f.startswith(".") or os.path.islink(p):
          continue
        try:
          st = os.stat(p)
        except OSError:
          continue
        seen.add(p)
        n += 1
        if n > MAX_FILES:
          return
        yield p, st.st_mtime, st.st_size


def load():
  with open(MANIFEST) as fh:
    return json.load(fh)


def changed():
  base = load()["files"]
  out = []
  for p, m, s in walk():
    old = base.get(p)
    if old is None:
      out.append((p, True))
    elif abs(old[0] - m) > 1e-3 or old[1] != s:
      out.append((p, False))
  return out


def dest(p):
  return os.path.join(cand, "files", os.path.splitdrive(p)[1].lstrip("/\\"))


if cmd == "baseline":
  files, total, backed, dirs0 = {}, 0, {}, []
  for root in roots:
    for d, dn, _ in os.walk(root):
      dirs0.append(d)
  os.makedirs(BACKUP, exist_ok=True)
  for p, m, s in walk():
    files[p] = [m, s]
    if s <= SMALL and total + s <= BACKUP_TOTAL:
      try:
        b = os.path.join(BACKUP, str(len(backed)))
        shutil.copy2(p, b)
        backed[p] = b
        total += s
      except OSError:
        pass
  with open(MANIFEST, "w") as fh:
    json.dump({"files": files, "backup": backed, "dirs": dirs0}, fh)
  print(json.dumps({"ok": True, "files": len(files)}))

elif cmd == "archive":
  items = changed()
  os.makedirs(cand, exist_ok=True)
  saved = []
  for p, is_new in items:
    if os.path.getsize(p) > MAX_COPY:
      continue
    d = dest(p)
    os.makedirs(os.path.dirname(d), exist_ok=True)
    shutil.copy2(p, d)
    saved.append(p)
  for p in EXTRA:
    if os.path.isfile(p):
      shutil.copy2(p, os.path.join(cand, os.path.basename(p)))
  with open(os.path.join(cand, "manifest.json"), "w") as fh:
    json.dump({"files": saved}, fh)
  # every copy worked: now give the next candidate a clean slate
  backup = load()["backup"]
  for p, is_new in items:
    try:
      if is_new:
        os.remove(p)
      elif p in backup:
        shutil.copy2(backup[p], p)
    except OSError:
      pass
  known = set(load()["dirs"])
  for root in roots:
    for d, dirs, files in os.walk(root, topdown=False):
      if d != root and d not in known and not os.listdir(d):
        try:
          os.rmdir(d)
        except OSError:
          pass
  for p in EXTRA:
    try:
      os.remove(p)
    except OSError:
      pass
  print(json.dumps({"ok": True, "files": len(saved)}))

elif cmd == "save":
  # non-destructive copy of the current files, so a repair can be undone
  shutil.rmtree(cand, ignore_errors=True)
  os.makedirs(cand, exist_ok=True)
  saved, everything, total, truncated = [], [], 0, False
  required = set(json.loads(flag)) if flag else set()
  items = sorted(walk(), key=lambda item: item[0] not in required)
  for p, m, s in items:
    everything.append(p)
    if s > MAX_COPY or total + s > BACKUP_TOTAL:
      truncated = True
      continue
    d = dest(p)
    os.makedirs(os.path.dirname(d), exist_ok=True)
    shutil.copy2(p, d)
    saved.append(p)
    total += s
  if required.difference(saved):
    print(json.dumps({"ok": False}))
    sys.exit(1)
  if len(everything) >= MAX_FILES:
    truncated = True
  for p in EXTRA:
    if os.path.isfile(p):
      shutil.copy2(p, os.path.join(cand, os.path.basename(p)))
  with open(os.path.join(cand, "manifest.json"), "w") as fh:
    json.dump({"files": saved, "all": everything, "complete": not truncated}, fh)
  print(json.dumps({"ok": True, "files": len(saved)}))

elif cmd == "rollback":
  with open(os.path.join(cand, "manifest.json")) as fh:
    snap = json.load(fh)
  n = 0
  for p in snap["files"]:
    if not any(os.path.normpath(p).startswith(os.path.normpath(r) + os.sep) for r in roots):
      continue
    os.makedirs(os.path.dirname(p), exist_ok=True)
    shutil.copy2(dest(p), p)
    n += 1
  if snap.get("complete"):
    before = set(snap["all"])
    for p, m, s in list(walk()):
      if p not in before:
        try:
          os.remove(p)
        except OSError:
          pass
  for name in ("spec_suite.py", "constraints.md"):
    src = os.path.join(cand, name)
    if os.path.isfile(src):
      shutil.copy2(src, os.path.join(TMP, name))
  print(json.dumps({"ok": True, "files": n}))

elif cmd == "restore":
  if flag == "if-empty" and changed():
    print(json.dumps({"ok": True, "files": 0, "skipped": True}))
    sys.exit(0)
  with open(os.path.join(cand, "manifest.json")) as fh:
    saved = json.load(fh)["files"]
  n = 0
  for p in saved:
    if not any(os.path.normpath(p).startswith(os.path.normpath(r) + os.sep) for r in roots):
      continue
    os.makedirs(os.path.dirname(p), exist_ok=True)
    shutil.copy2(dest(p), p)
    n += 1
  for name in ("spec_suite.py", "constraints.md"):
    src = os.path.join(cand, name)
    if os.path.isfile(src):
      shutil.copy2(src, os.path.join(TMP, name))
  print(json.dumps({"ok": True, "files": n}))
'''


def parse_result(output: str) -> int:
  """Returns the `files` count from the script's JSON line, or -1."""
  for line in reversed((output or "").strip().splitlines()):
    if line.startswith("{"):
      try:
        data = json.loads(line)
      except ValueError:
        return -1
      if data.get("ok"):
        return int(data.get("files", 0))
      return -1
  return -1


async def _run(session, workdir: str, cmd: str, cand_dir: str, flag: str = "") -> int:
  """Runs one script command in the container; -1 on any failure."""
  try:
    await session.write_file(SCRIPT_PATH, TOURNEY_SCRIPT)
    command = (
        f"python3 {SCRIPT_PATH} {cmd} {shlex.quote(workdir or '/')}"
        f" {shlex.quote(cand_dir)} {shlex.quote(flag) if flag else ''}"
    ).rstrip()
    result = await session.exec(command, 300)
    return parse_result(result.get("output", ""))
  except Exception:  # pylint: disable=broad-exception-caught
    return -1


async def snapshot_baseline(session, workdir: str) -> bool:
  """Records pre-existing files; True when the tournament can run safely."""
  return await _run(session, workdir, "baseline", "/tmp/_unused") >= 0


async def archive_candidate(session, workdir: str, cand_dir: str) -> int:
  """Archives new/modified deliverables into `cand_dir` and cleans the slate.

  Returns:
    The number of archived deliverable files, or -1 on failure (in which case
    nothing was removed from the workspace).
  """
  return await _run(session, workdir, "archive", cand_dir)


async def restore_candidate(
    session, workdir: str, cand_dir: str, only_if_empty: bool = False
) -> int:
  """Copies a candidate's deliverables back; -1 on failure."""
  return await _run(
      session, workdir, "restore", cand_dir, "if-empty" if only_if_empty else ""
  )


async def safe_restore(session, workdir: str, cand_dir: str) -> int:
  """Restores `cand_dir` when the workspace has no deliverables, even after cancel.

  A cancelled session refuses requests, so its flag is lifted briefly (the
  evaluator only gives a task about two seconds to answer after cancel).
  """
  cancelled = getattr(session, "cancelled", None)
  was_set = cancelled is not None and cancelled.is_set()
  if was_set:
    cancelled.clear()
  try:
    return await asyncio.wait_for(
        restore_candidate(session, workdir, cand_dir, True), 5
    )
  except BaseException:  # pylint: disable=broad-exception-caught
    return -1
  finally:
    if was_set:
      cancelled.set()


async def checkpoint_workspace(session, workdir: str, required=()) -> int:
  """Copies the current workspace files to `CHECKPOINT_DIR`; -1 on failure.

  Required paths get backup priority. A missing backup for any required path
  fails the checkpoint before a repair can begin.
  """
  return await _run(session, workdir, "save", CHECKPOINT_DIR, json.dumps(sorted(required)))


async def rollback_workspace(session, workdir: str) -> int:
  """Puts the checkpointed files back and removes files created since.

  Works after a cancel too (see `safe_restore`). Returns -1 on failure.
  """
  cancelled = getattr(session, "cancelled", None)
  was_set = cancelled is not None and cancelled.is_set()
  if was_set:
    cancelled.clear()
  try:
    return await _run(session, workdir, "rollback", CHECKPOINT_DIR)
  finally:
    if was_set:
      cancelled.set()
