"""Deterministic check seam: runs on Hermes's final answer before `done`.

`final_answer` is called once per task with the answer Hermes produced. Add
cheap, safe checks to `CHECKS` (each takes the answer text and returns it,
possibly fixed, or a warning string to log). A check must never raise or block:
`final_answer` swallows errors so a broken check cannot lose a finished answer.
"""

from typing import Callable

# Each check: answer text -> (possibly fixed answer, warning or "").
Check = Callable[[str], tuple[str, str]]
CHECKS: list[Check] = []


def final_answer(answer: str, fallback: str = "") -> tuple[str, list[str]]:
  """Cleans up and checks the final answer.

  Args:
    answer: Hermes's final answer text.
    fallback: Text to use when `answer` is empty (the last streamed text).

  Returns:
    A tuple of `(answer_to_send, warnings)`. The answer is never empty.
  """
  text = (answer or fallback or "").strip()
  warnings: list[str] = []
  for check in CHECKS:
    try:
      text, warning = check(text)
    except Exception as exc:  # pylint: disable=broad-exception-caught
      warning = f"{getattr(check, '__name__', 'check')} failed: {exc}"
    if warning:
      warnings.append(warning)
  return text or "(no final answer was produced)", warnings
