"""Instruction hook: the one place to add engineering guidance for the model.

`build_instruction` runs once per task. Full engineering tasks (time limit of
`FULL_TASK_SEC` or more) get `ENGINEERING_NOTES` before the task text; short
tasks, such as `kit check`'s smoke, MCP and cancel stages, get the task as sent.
Keep the notes short, because they are read on every full task.
"""

# Tasks with at least this many seconds are full engineering tasks.
FULL_TASK_SEC = 900

ENGINEERING_NOTES = """\
Engineering playbook (general; the task text below always wins):

1. Inventory first. List every file under the task folders (PDF, .xlsx, .docx,
   .eml, DXF/IFC/drawings, data) and read each one that could matter. Watch for
   superseded revisions, older dates and distractor sheets; use the latest valid
   source. Note the exact file, sheet/page and date for every input number.
2. Constraint matrix. Write `/tmp/constraints.md` (scratch only; never put it in
   a deliverable folder). One row per requirement: HARD or SOFT, value, unit,
   the objective to optimise, and the exact output path and format required.
3. Compute with code. Use Python (numpy, scipy, pandas) rather than mental
   arithmetic; keep units explicit. First produce and save a deliverable that
   meets every HARD constraint, then improve the objective, and re-verify all
   constraints after every edit. Never trade a HARD constraint for the objective.
4. Self-audit before finishing. Open each deliverable at its exact path: it is
   non-empty and a valid file of the required format, spreadsheets have no
   formula errors, no NaN/Inf anywhere, and numbers in memos match your scripts.
   End with a short summary: deliverable paths, key results, constraint margins.
"""


def build_instruction(task_instruction: str, timeout_sec: float | None = None) -> str:
  """Returns the instruction text handed to Hermes.

  Args:
    task_instruction: The task's instruction exactly as the evaluator sent it.
    timeout_sec: The task's time limit in seconds, if known.

  Returns:
    `task_instruction`, preceded by `ENGINEERING_NOTES` on a full task.
  """
  notes = ENGINEERING_NOTES.strip()
  if not notes or not timeout_sec or timeout_sec < FULL_TASK_SEC:
    return task_instruction
  return f"{notes}\n\n---\n\n{task_instruction}"


def fix_instruction(defects: list[str]) -> str:
  """Returns the one-shot repair request built from checker defects."""
  listing = "\n".join(f"- {d}" for d in defects)
  return (
      "An automatic check of the deliverables found these defects:\n"
      f"{listing}\n\n"
      "Repair exactly these files in place (regenerate them with code if"
      " needed), keep every other constraint of the original task satisfied,"
      " confirm each file now opens correctly, then reply with a one-paragraph"
      " summary of what you fixed."
  )
