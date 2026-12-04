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

## Files

| File | What it is |
|---|---|
| `submission.yaml` | Name, model, how Hermes is installed, how the server starts |
| `serve.py` | Builds Hermes's config, runs it, returns the answer |
| `prompts.py` | **Seam:** `build_instruction()`; fill `ENGINEERING_NOTES` (constraint matrix, source quoting) |
| `checks.py` | **Seam:** `final_answer()`; add safe deterministic checks to `CHECKS` |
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
