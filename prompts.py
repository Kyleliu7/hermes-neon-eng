"""Instruction hook: the one place to add engineering guidance for the model.

`build_instruction` runs once per task. It receives the task's own instruction
and returns the text Hermes is given. Today it adds nothing, so behaviour is
identical to the plain Hermes sample. Put new guidance in `ENGINEERING_NOTES`
(for example a constraint matrix to fill in, or a rule to quote the source of
every number); keep it short, because it is read on every task.
"""

# Extra guidance placed before the task. Empty means "do not touch the task".
ENGINEERING_NOTES = ""


def build_instruction(task_instruction: str) -> str:
  """Returns the instruction text handed to Hermes.

  Args:
    task_instruction: The task's instruction exactly as the evaluator sent it.

  Returns:
    `task_instruction`, preceded by `ENGINEERING_NOTES` when that is set.
  """
  notes = ENGINEERING_NOTES.strip()
  if not notes:
    return task_instruction
  return f"{notes}\n\n---\n\n{task_instruction}"
