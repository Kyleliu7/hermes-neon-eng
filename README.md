# hermes-neon-eng

[Hermes Agent](https://github.com/NousResearch/hermes-agent) (pinned `v0.22.2`)
running on `google-cloud/gemini-4-neon` over OpenAI Chat Completions. It is the
`hermes-opus` sample with everything Claude-specific removed.

## How a task runs

`serve.py` makes a temporary Hermes home (config + the `task_env` plugin), starts
the relay, runs `hermes chat` on the instruction, and returns its final answer.
Shell and file tools run inside the task container through the relay; the task's
MCP servers are passed through; Hermes keeps its subagent delegation, context
compression and its wrap-up notice before the deadline. Cancel and `done` are
handled by `taskbridge.py`.

## Engineering upgrades

- **Startup retry:** if `hermes chat` exits non-zero before emitting any event
  (Hermes v0.22.2's intermittent `_DeadlockError`), it is run once more after a
  short pause.
- **Playbook:** full tasks (>= 900 s) get an inventory / constraint-matrix /
  code-first / self-audit prompt; short `kit check` stages are untouched.
- **Deliverable gate:** on full tasks with > 180 s left, a zero-model-call script
  checks `/output` and recently changed files (zip, xlsx errors and NaN/Inf, docx,
  pdf, py, ifc). On critical defects with > 300 s left, Hermes gets one repair
  turn with the exact defect list, then the gate re-runs.
- **Verifier + repair loop:** on full tasks with > 600 s left (and `ENABLE_ENG_VERIFIER`
  not `0`), a fresh-context Hermes peer reviewer re-reads the inputs, inspects the saved
  deliverables, runs an independent `/tmp/verify_audit.py` and ends with `VERDICT: PASS|FAIL`
  (time cap min(35% of remaining, 1800 s)). On `FAIL` with > 420 s left, one repair turn runs,
  then the gate re-runs. Unparseable output counts as PASS; cancel aborts both.

## Files

| File | What it is |
|---|---|
| `submission.yaml` | Name, model, how Hermes is installed, how the server starts |
| `serve.py` | Builds Hermes's config, runs it, returns the answer |
| `prompts.py` | **Seam:** `build_instruction()`, `verifier_instruction()`, `repair_from_review_instruction()`; `ENGINEERING_NOTES` playbook, added only when the time limit is >= 900 s |
| `checks.py` | **Seam:** `final_answer()`, `parse_verdict()` plus `deterministic_gate()`, a stdlib-only deliverable check run in the task container |
| `taskbridge.py` | Serve protocol, relay, MCP passthrough (unchanged from the sample) |
| `task_env/` | Hermes plugin that runs commands in the task container (unchanged) |
| `tests/test_entry.py` | Offline tests: `python -m unittest discover -s tests` |
| `.gitattributes`, `.gitignore` | LF line endings; keep keys and caches out |

## Removed from `hermes-opus`

- `thinking_patch.py`: only kept Claude's signed thinking blocks. Hermes already
  returns Gemini's tool-call thought signature (`extra_content`) on Chat
  Completions, so nothing replaces it.
- The `anthropic` provider branch, `ANTHROPIC_*` variables, the `--extra anthropic`
  install, the Claude context-window constant and max-effort selection.
- Per-model effort table: effort is `high` (Gemini's top level); set
  `REASONING_EFFORT` to override.
- `CONTEXT_LENGTH` is optional: set it only if Hermes guesses Neon's window too small.
