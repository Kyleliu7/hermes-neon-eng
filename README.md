# hermes-neon-eng

[Hermes Agent](https://github.com/NousResearch/hermes-agent) (pinned `v0.22.2`)
running on `google-cloud/gemini-4-hydrogen` over OpenAI Chat Completions. It is the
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
- **Rate-limit backoff:** a turn that fails on a rate limit or overload (429, 503,
  resource exhausted) is rerun after 30, 60 and 120 s (`RATE_LIMIT_BACKOFF_SEC="30,60,120"`,
  at most 3 retries). Cancel ends the pause at once, and no retry starts without time for it.
  Raw API/CLI error strings never replace a real summary as the final message.
- **Pre-scan (`prescan.py`):** on full tasks (>= 900 s) a stdlib-only script run in the
  container lists input files by type, sorts `.eml` oldest -> newest with Date, From, To,
  optional Cc and Subject, lists `.xlsx` sheet names and flags revision markers.
  The *Chronological Authority Map* is limited to 5,500 characters and
  added to the worker, verifier and repair instructions. Any error yields an empty map.
- **Playbook:** full tasks get a 4-phase prompt: authority + executable `/tmp/spec_suite.py`,
  feasible first (0 FAIL), optimization and final audit. After feasibility,
  `/tmp/optimize.py` ranks the five biggest cost or objective drivers and sweeps
  them against the suite. The worker, verifier and judge cross-check summary
  figures against raw data, audit routing and revisions, and issue a HOLD for
  unresolved governing discrepancies or broken hold points.
  The default 1–2% safety margin can narrow to 0.25–0.5% only when the buffered
  optimum misses a stated objective bound and the spec suite verifies formula
  precision. The final reply includes dispositions, holds, verified numbers and
  margins, deliverable paths and source citations.
  Short `kit check` stages (< 900 s) skip the pre-scan, playbook, tournament, gate and verifier.
- **Independent source review:** Before design, a fresh Hermes session
  inventories and reads inputs for full tasks naming a register CSV/XLSX or
  requesting a requirements, constraint or compliance register. It also reviews
  verification, acceptance and similar decisions with an explicit output path,
  independently of the output format.
  For these, it checks whether assumptions and limits apply to the specific
  location, entity and revision, then links the evidence to findings
  without requiring a separate register. It needs at
  least 1,200 seconds left and a non-root work directory. This adds a model
  call stage. Set `ENABLE_SOURCE_REVIEW=0` to disable it. Defaults are 40 turns
  (`MAX_TURNS_SOURCES`) and the lesser of 300 seconds (`SOURCE_REVIEW_SEC`)
  or 12% of remaining time. The first 200 visible inputs are listed in
  `/tmp/review_sources.json`. The reviewer writes atomic obligations, evidence,
  exclusions and unresolved sources to `/tmp/source_review.jsonl`. The harness
  checks record structure and source paths and marks incomplete work. For
  register tasks the checklist stays in memory until the worker finishes, then
  the reviewer gets `/tmp/requirements_ledger.jsonl`. This avoids using draft
  obligations as submission rows. This pass skips register tasks when peer
  review is disabled or tournament mode is active. Decision memos get the
  checklist before drafting and a fresh copy at peer review.
  The worker and reviewer must check the original documents and actual register.
  A valid record does not establish that its interpretation is correct.
  Missing or oversized drafts (>512 KiB) fall back to manual review.
- **Register review (v17):** Full tasks naming one register CSV or XLSX get a
  source scan before design only when `ENABLE_REGISTER_SCAN=1`. Disabled by
  default. In one seismic run, zero remaining hints coincided with 23 missed
  requirements. Never interpret a clean scan as proof of register completeness.
  The task-side scanner writes source excerpts and scan warnings to
  `/tmp/source_clauses.jsonl`. It samples up to 80 files, 20 pages per PDF,
  30 excerpts per source and 320 overall. Each invocation has a 35 s timeout.
  PDF and Excel extraction use PyMuPDF and openpyxl when available in the task.
  Before independent review, the scanner reads the actual register (including
  inside the specified ZIP) and compares document and clause citations and
  overlapping terms. The reviewer checks `/tmp/register_gaps.jsonl` against
  original sources. The check repeats after a revised answer. Counts are
  heuristic leads, not grading estimates. Only Document/Clause headers are
  recognized. Review library references, dates, numeric values, unsupported
  formats and scope independently. Scan failure leaves manual review enabled.
- **Deliverable gate:** on full tasks with > 180 s left, a zero-model-call script
  checks `/output` and recently changed files (zip, xlsx errors and NaN/Inf, docx,
  pdf, py, ifc). On critical defects with > 300 s left, Hermes gets one repair
  turn with the exact defect list, then the gate re-runs. The gate prioritizes
  literal absolute file paths in explicit output directives. Missing required files
  are defects. The Word check parses the document body and flags malformed or
  blank documents. Format repairs receive the original task alongside the defects.
  Zero nonempty files or skipped files due to scan limits are logged
  as incomplete coverage. This cannot infer every deliverable from prose.
  Repairs roll back on new defect identities (path and category, ignoring counts), lost checked paths or lost coverage.
  IFC AABB overlaps are advisory only. The serialized report stays within 85,000 bytes by grouping and capping defects.
- **Verifier + repair loop:** on full tasks with > 600 s left (and `ENABLE_ENG_VERIFIER`
  not `0`), a fresh-context Hermes peer reviewer re-reads the inputs, inspects the saved
  deliverables, runs an independent `/tmp/verify_audit.py` and ends with `VERDICT: PASS|FAIL`
  (time cap min(35% of remaining, 1800 s)). On `FAIL` with > 420 s left, one repair turn runs,
  then the gate re-runs. Explicit failure lines override a missing or contradictory
  verdict. An inconclusive review is UNKNOWN and gets at most one more review
  (120 s maximum, preserving 420 s for repair). The verifier also reviews
  `/tmp/spec_suite.py` for missing constraints; the repair turn must extend it and re-run it in full.
- **Repair budget (v18):** The initial format fix, reviewer-requested repair and
  follow-up format fix share 600 seconds of model time per task
  (`REPAIR_BUDGET_SEC`, positive seconds), including retry waits. Verification,
  file checks and checkpoints are separate. Repair chats reserve 180 seconds
  for the final gate and recovery. A stopped, failed or answerless repair
  triggers rollback even when a partial answer was streamed. An external
  process kill can still interrupt cleanup.
- **Stage timing:** The single worker gets at most 65% of remaining time on full
  tasks with verification enabled. Each stage shares an absolute subprocess
  deadline across retries. Setup, cleanup and gate calls take additional time.
  The task deadline still applies. Short checks retain their original budget.
- **Logging:** Each attempt emits a JSON stage record with elapsed time, remaining
  time, event count, process status and failure flag. `serve.log` gets the pre-scan size, the verifier verdict and a truncated report,
  and `checks.py: checked N files, M defects` after each deliverable gate.
- **Tournament:** The submission sets `TOURNAMENT_CANDIDATES=1` for a single candidate.
  With `TOURNAMENT_CANDIDATES=2`, full tasks with > 2400 s left run
  two isolated candidates (Conservative Code-First vs Independent Alternative / Optimization-First,
  each <= min(35% of remaining, 3600 s)), then a fresh-context Adversarial Judge & Synthesizer that
  cross-tests both spec suites in `/tmp/judge_audit.py` and writes the final deliverables, then the
  deliverable gate (+1 format fix). The judge consolidates overlapping register
  rows within any stated cap while retaining every verified requirement.
  `tournament.py` records a `(path, mtime, size)` baseline (no
  input copying), archives only new/modified deliverables to `/tmp/cand_1|2`, and cleans the slate.
  Any snapshot/archive failure, low time or empty candidate falls back to the v4 flow; a cancel
  after candidate 1 restores `/tmp/cand_1` if the workspace is empty. Set
  `TOURNAMENT_CANDIDATES=1` in the serve environment for a single candidate.
  Progress is logged as `tournament: cand_1 done`, `tournament: cand_2 done` and `tournament: judge done`
  (or `... failed (reason)`). A failed judge restores candidate 1, or candidate 2 when only
  candidate 1 has format defects or no summary, and returns that candidate's summary.
- **Adaptive tournament:** The submission sets `TOURNAMENT_ADAPTIVE=1`. When candidate 1 has no
  format defects, a verifier triage (cap min(15% of remaining, 600 s)) reviews it; an explicit
  `VERDICT: PASS` returns it without candidate 2 or the judge. Otherwise candidate 2 runs
  independently and the judge receives the triage findings. `TOURNAMENT_ADAPTIVE=0` always runs both.

- **Vision (`view_image`):** Hermes v0.22.2 cannot show a model pixels returned by a tool (an MCP
  `ImageContent` block becomes a `MEDIA:` text tag, Chat Completions tool results are text only, and its
  `vision` toolset reads host files, so that toolset stays off). `vision_mcp.py` is a stdlib stdio MCP
  server wired into Hermes's `mcp_servers` (server `viewer`, not `vision`, which would be stripped with Hermes's disabled `vision` toolset; tool `mcp__viewer__view_image`, with `tools.tool_search.enabled: off` so it is a direct tool). It reads
  small images through the relay. It renders PDF pages and crops or downsizes images in the task
  container before transferring a PNG of at most 2 MB. It sends the image to the declared `MODEL_NAME`
  with a 240-second deadline, a 4096-token output cap, up to two retries on HTTP 429/503, and reports gateway failures as MCP tool errors. The key comes
  from the `${TASK_MODEL_API_KEY}` environment reference. Set `ENABLE_VISION_MCP=0` to disable the tool or
  `VISION_NATIVE_IMAGE=1` to include the image block in successful responses.
- **Turn caps:** each stage gets its own `agent.max_turns`: worker/candidates/judge 220
  (`MAX_TURNS_WORKER`), verifier and triage 50 (`MAX_TURNS_VERIFIER`), repair 120 (`MAX_TURNS_REPAIR`).
- **Unchanged-stub gate:** on full tasks the `.py` files shipped with the task are hashed at start; the gate
  flags `solution.py` (or any `.py` in `/output`) that is byte-identical to its shipped stub or only raises
  `NotImplementedError`/`SystemExit`.
- **Snapshot-guarded repair:** before each repair turn the workspace files are copied to
  `/tmp/_repair_checkpoint`. A failed post-repair gate, additional defects, or a missing previously
  checked non-empty file triggers rollback. So does severe data loss in a `.csv`, `.json`
  or `.xlsx` table (also inside `.zip`): at least three populated fields and 10% of the table
  cleared beyond what deleted rows explain while hard defects do not decrease, or a measured
  file or archive member emptied or removed.
- **Playbook additions:** `view_image` for drawings, strict 3D rules (early end-to-end skeleton, no
  unrequested geometry, flush contact clashes in clearance checks unless contact is specified,
  >= 5% / 50 mm clearance, coordinates re-derived from the
  source before `/tmp/spec_suite.py`) and register rules (one atomic row per constraint, bare IDs, every
  independent invalidation ground checked) reach the worker, verifier, repair and judge prompts.

## Files

| File | What it is |
|---|---|
| `submission.yaml` | Name, model, how Hermes is installed, how the server starts |
| `serve.py` | Builds Hermes's config, runs it, returns the answer |
| `prescan.py` | Pre-scan script + `authority_map()` run before the worker |
| `prompts.py` | **Seam:** `build_instruction()`, `verifier_instruction()`, `repair_from_review_instruction()`; `ENGINEERING_NOTES` playbook, added only when the time limit is >= 900 s |
| `checks.py` | **Seam:** `final_answer()`, `parse_verdict()` plus `deterministic_gate()`, a stdlib-only deliverable check run in the task container |
| `tournament.py` | Stdlib-only baseline / archive / restore helper for the best-of-2 tournament, plus the pre-repair checkpoint / rollback |
| `vision_mcp.py` | Stdio MCP server with the `view_image` tool (images and PDF pages) |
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
  `REASONING_EFFORT` to override, for example `max` when the selected model supports it.
- `CONTEXT_LENGTH` is optional: set it only if Hermes guesses Neon's window too small.
