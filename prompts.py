"""Instruction hook: the one place to add engineering guidance for the model.

`build_instruction` runs once per task. Full engineering tasks (time limit of
`FULL_TASK_SEC` or more) get `ENGINEERING_NOTES` before the task text; short
tasks, such as `kit check`'s smoke, MCP and cancel stages, get the task as sent.
Keep the notes short, because they are read on every full task.
"""

# Tasks with at least this many seconds are full engineering tasks.
FULL_TASK_SEC = 900

ENGINEERING_NOTES = """Engineering playbook (general; the task text below always wins):

Phase 1 - Authority and spec-as-code. Read every input file that could matter
(PDF, .xlsx, .docx, .eml, drawings/CAD, data). Use the Chronological Authority
Map if given: newer emails and revisions override older ones; ignore superseded
or draft distractors, and note file, sheet/page and date for each input number.
Before designing, write an executable constraint suite `/tmp/spec_suite.py`
(scratch only, never in a deliverable folder): explicit assertions plus numeric
margin printouts for EVERY hard safety/code/feasibility constraint, unit, load
case or scenario, required output path/format, and stated cost/objective bound.
It prints one PASS/FAIL line per check and a final `N FAIL` count.

Phase 2 - Feasible first. Solve in Python (numpy, scipy, pandas; explicit
units, no mental arithmetic). Save a deliverable, then run `/tmp/spec_suite.py`
until ALL hard constraints pass in ALL scenarios (0 FAIL).

Phase 3 - Parametric optimization. Once feasible, write a short sweep or
optimizer (grid/discrete search or scipy.optimize over the main design
variables) that tests cheaper/better alternatives against `/tmp/spec_suite.py`.
Keep only changes where every assertion still passes; never trade a HARD
constraint for the objective.

Phase 4 - Assemble and audit. Build the deliverables at their exact required
paths (non-empty, valid format, no formula errors, no NaN/Inf), make numbers in
BOM, tables and memos match the code outputs, and re-run `/tmp/spec_suite.py`
one last time. End with a short summary: paths, key results, constraint margins.
"""


def with_authority_map(text: str, authority_map: str = "") -> str:
  """Appends the pre-scan authority map to instruction text, if there is one."""
  authority_map = (authority_map or "").strip()
  return text + chr(10) * 2 + authority_map if authority_map else text


def build_instruction(
    task_instruction: str,
    timeout_sec: float | None = None,
    authority_map: str = "",
) -> str:
  """Returns the instruction text handed to Hermes.

  Args:
    task_instruction: The task's instruction exactly as the evaluator sent it.
    timeout_sec: The task's time limit in seconds, if known.
    authority_map: Pre-scan inventory text (full tasks only).

  Returns:
    `task_instruction`, preceded by `ENGINEERING_NOTES` on a full task.
  """
  notes = ENGINEERING_NOTES.strip()
  if not notes or not timeout_sec or timeout_sec < FULL_TASK_SEC:
    return task_instruction
  return f"{with_authority_map(notes, authority_map)}\n\n---\n\n{task_instruction}"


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


def verifier_instruction(
    original_instruction: str, worker_summary: str, authority_map: str = ""
) -> str:
  """Returns the fresh-context peer-review request (general, any discipline)."""
  return with_authority_map(f"""You are a skeptical Peer-Review Engineer with a fresh context. Another engineer
has finished the task below. Independently verify the work; do not trust their
summary and do not modify any deliverable.

1. Re-read the original task and scan every project input file (PDF, .eml
   emails, .xlsx, .docx, drawings/CAD, data). Check the Chronological Authority
   Map (if given) for superseded revisions and newer emails that override
   older inputs, and for missed requirements, edge-case scenarios or load cases.
2. Open the actual saved deliverables in /output and the working directory.
3. Read the worker's `/tmp/spec_suite.py` (if it exists) and look for MISSING
   constraints or scenarios, wrong formulas or units, loose margins and
   over-cost or over-conservative designs.
4. Write or extend your own `/tmp/verify_audit.py` (never in a deliverable
   folder). Recompute the key numbers independently and test EVERY hard safety,
   code and feasibility constraint across EVERY applicable scenario or load
   case, plus any stated cost or objective bound.
5. End with a final line exactly `VERDICT: PASS` or `VERDICT: FAIL`, followed by
   a concise numbered list of exact engineering defects, missed constraints,
   failing scenarios and concrete optimization/repair actions.

=== ORIGINAL TASK ===
{original_instruction}

=== WORKER SUMMARY (unverified) ===
{worker_summary or "(none)"}
""", authority_map)


def repair_from_review_instruction(
    original_instruction: str, review_report: str, authority_map: str = ""
) -> str:
  """Returns the repair-and-optimize request built from a failed peer review."""
  return with_authority_map(f"""An independent peer review of your work returned VERDICT: FAIL.

=== PEER REVIEW ===
{review_report}

=== ORIGINAL TASK ===
{original_instruction}

Fix every FAIL item:
1. Add EVERY newly caught constraint, scenario or corrected formula to
   `/tmp/spec_suite.py`, and re-run the FULL suite after every edit so fixing
   one item cannot silently break another (0 FAIL required).
2. If utilization margins are loose or the design is over budget or
   over-conservative, run a parametric cost/objective optimization pass
   against the suite, keeping 100% hard-constraint compliance.
3. Update all deliverables cleanly at their required paths, make memo/BOM
   numbers match the code, confirm each file opens correctly, and finish with
   a short summary of the verified margins.
""", authority_map)
