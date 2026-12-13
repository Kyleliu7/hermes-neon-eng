"""Instruction hook: the one place to add engineering guidance for the model.

`build_instruction` runs once per task. Full engineering tasks (time limit of
`FULL_TASK_SEC` or more) get `ENGINEERING_NOTES` before the task text; short
tasks, such as `kit check`'s smoke, MCP and cancel stages, get the task as sent.
Keep the notes short, because they are read on every full task.
"""

# Tasks with at least this many seconds are full engineering tasks.
FULL_TASK_SEC = 900

_OPTIMIZATION_GUARDS = """Keep a 1–2% safety margin inside tight hard inequality caps whenever feasible.
Only if the buffered optimum misses a stated cost, savings or objective bound,
tighten the margin to 0.25–0.5% after verifying the exact formulas at full
precision against `{audit_path}`.
Flag any sign change in a recomputed margin immediately. For discrete catalogs,
equipment lineups, sizing tables or other combinatorial choices, exhaustively
enumerate the full feasible combination space whenever tractable (<= 10^6 states),
or solve globally via MILP, branch-and-bound or dynamic programming."""

OPTIMIZATION_GUARDS = _OPTIMIZATION_GUARDS.format(audit_path="/tmp/spec_suite.py")

OPTIMIZATION = f"""After G = 1 feasibility (all hard assertions passing), write and run a fresh
`/tmp/optimize.py` in Python. Break down total cost or the primary objective by
component or line item and print the top 5 cost/objective drivers (or all if
fewer exist). Use a parametric/discrete sweep against `/tmp/spec_suite.py` to
explore those drivers and improve O'.
{OPTIMIZATION_GUARDS}
Keep 100% of hard assertions passing. For searches without a tractable global
solve, continue until any stated cost/objective bound is met or no further feasible improvement
exists within the supported search space. Track the objective bound separately
if the initial feasible design misses it. Verify the final bound and report any shortfall."""

GEOMETRY_FIXTURE = """For any spatial, 3D, CAD, BIM, IFC, DXF or script-generated artifact, first
round-trip a one-object fixture at known nonzero (X, Y, Z) with known dimensions.
Reopen the saved fixture with an independent geometry reader (e.g.
ifcopenshell.geom.create_shape or ezdxf). Assert tessellation succeeds and
world-space coordinates and extents match intended values in target units within 1%."""

ARTIFACT_ROUND_TRIP = f"""{GEOMETRY_FIXTURE}
For every run of `/tmp/spec_suite.py` or `/tmp/judge_audit.py`,
re-execute any generator in a clean temp directory and reopen the
final artifact on disk. Use file readback exclusively and resolve any numeric
mismatch even if it appears to stem from an API convention."""

FORENSIC_AUDIT = """Cross-check EVERY parameter and column in raw source tables (.xlsx, .csv, lab
or field logs, drawings) against narrative summaries and calculation inputs —
never stop after finding one discrepancy; use governing raw data when a
narrative disagrees. Audit .eml/transmittal routing (From / To / Cc) and
explicitly state who actually received key field or monitoring records (by
name and party/role), not just future transmittal rules. Compare every cited
drawing/spec revision and date in calculations against the actual title-block
or revision-table issue date on the source document and flag any mismatch.
Verify authority and applicability before treating a newer record as
controlling. When a contract/spec clause conditions subsequent loading,
placement, or construction milestones on written verification of an open item,
explicitly impose and enforce the HOLD on that upcoming milestone/placement
until resolved and verified — never decline to hold or defer to schedule
pressure, and never approve while a hold remains."""

GEOMETRY_AND_AUDIT = """Model openings, cutouts, voids and keep-out zones explicitly as excluded
geometry in Python; assert zero overlap with openings and derive all BOM or
schedule quantities programmatically from the exact same element/cell array.
Independently re-derive reported demands from source inputs and governing combinations.
Check orthogonal axis orientation for directional loads. For a solved numerical
model, recover all reported shears, moments, boundary (including chord) and
collector forces, reactions and deflections from that solution. Integrate stress
or shear over the relevant cuts as needed. Verify static equilibrium (sum of
forces and moments zero for each static load case, within numerical tolerance).
Do not substitute single-span or tributary shortcuts for irregular or
multi-support geometry.
For uplift, overturning, buoyancy or other opposing loads, check counteracting
dead-load factors wherever applicable. Include eligible superimposed dead load
and component self-weight in D. In your audit script, print the gross demand,
D_superimposed, D_self_weight, factor*D_total and net demand in consistent units.
Apply each term once with the correct sign.
For every component, compute dimensionless DCR = demand / capacity for every
applicable limit state in every scenario, using matched demands and limits.
Include serviceability and operational limits.
Assign the governing scenario and limit state with programmatic argmax(DCR),
using the specified tie rule or a deterministic order if none is given.
Check each dependent item's base minimum even when no adjustment applies.
Recheck dependent sizes and margins after changing a primary selection.
In the design basis, cite each exception, state the default rule and the
threshold or condition that triggers the exception, and quantify its effect.
If a Requirements Register or Compliance Matrix is required, audit that EVERY
hard constraint, scenario/load case, geometric exclusion and code/contract rule
has an explicit, traceable register row (zero unregistered constraints, zero
fabricated rows)."""

VISION_NOTE = """Use `mcp__viewer__view_image` to visually inspect engineering drawings, plan
sheets, title blocks, revision clouds, redline bubbles and schematics even when
PDF text is extractable. `pdftotext` misses clouds, redlines, callouts and spatial
layout. Give the file path, PDF page, specific question and crop as needed.
For illegible coordinates, labels, callouts or boundary/service-entry locations,
re-call `mcp__viewer__view_image` with a tight `crop=[x0,y0,x1,y1]` until every
critical detail is fully legible. Never guess, approximate or hedge these details.
For 3D or spatial layouts, anchor the coordinate origin, axes and scale against
at least two independent sheets or drawings before generating geometry. Use
PIL or numpy to verify coordinates when helpful."""

SPATIAL_CHECKS = """Never invent unrequested background geometry (extra walls,
enclosures or decorative fixtures the spec does not ask for). Treat flush
touching (0 mm gap) as a clash for clearance-governed routing or separation
checks, unless the task explicitly requires mating, bearing, or structural
contact. Keep positive clearance margins (>= 5% or >= 50 mm where geometry
allows) and apply the same clearance checks to optional or diagnostic elements.
For routing, network or layout tasks, verify programmatically that each required
network or service connects to its declared boundary/service-entry anchor and
reaches all zones or units it must serve."""

SPATIAL_RULES = f"""3D / geometry discipline. Build a runnable end-to-end skeleton early (generator,
saved artifact, independent reader, `/tmp/spec_suite.py`) before deep extraction,
then refine it. {SPATIAL_CHECKS}
Re-derive every anchor, entry and datum coordinate directly from the source
drawings and specs, and write `/tmp/spec_suite.py` BEFORE finalizing the design."""

REGISTER_CHECKS = """Derive the required set from primary sources before counting rows.
Map each applicable requirement to supporting output and back. Deduplicate by
scope and condition. Record gaps and justified exclusions separately in scratch.
Test any stated coverage minimum against distinct supported matches. Never infer
coverage from row count or use a partial source inventory as the denominator.
Check for one atomic row per constraint, using the clause's
exact numbers and the task's wording for scope and applies-to fields. Validate
every CSV/table cell against its schema: ID, view and code columns hold bare
atomic identifiers with no appended narrative. For review or audit tasks, test every
independent invalidation ground separately: timing/dates, reviewer
credentials/registration, revision or superseded status, prior closure and
missing metadata."""

REGISTER_RULES = f"""Registers and tables. Generate any requirements or compliance register directly
from the `/tmp/spec_suite.py` assertions.
{REGISTER_CHECKS}"""

SCOPE_STATEMENTS = """In engineering memos and reviews, explicitly state applicable boundary/negative conclusions: unaffected items/ratings,
records/IDs absent from project files, data not used, and who solely holds approval/certification authority."""

FINAL_CONSISTENCY = """Reopen saved outputs and test field types, units and cardinality against
the requested schema. Keep single values separate from explanations. For each
reported selection, recompute the deciding criterion over all eligible cases,
including ties. Assert that the selected ID and value agree across outputs.
Before packaging, verify every distinct entity/plant/zone/circuit individually passes all hard constraints; one passing entity never implies all pass.
Cross-check every elevation, revision number, status and closing-section recommendation across the entire deliverable for self-contradiction."""

FINAL_REPLY = """Make the final assistant message self-contained. Include final dispositions and
any holds with release conditions, key verified numbers and margins, exact
deliverable paths and exact source citations for the governing evidence."""

INFEASIBILITY_RULE = """If a sizing or optimization solver reports no feasible solution or finds only
solutions far above the cost or budget bound, treat it as a bug in your engineering
model. Re-audit governing equations, units, load combinations and factors,
boundary and support conditions, and catalog or section tables directly against
raw source documents until feasibility is achieved. Never accept an infeasible fallback."""

AUDIT_REPORT = """For countable mandatory checks, build a scratch mapping from each
required item to its source and matching output location. Count each required
item at most once. Report a line REQUIRED COVERAGE: n/m with verified matches
and the required total as integers. Never divide output row count by source row
count. If the total is unknown, omit the ratio and explain the gap. List each unresolved discrepancy
on its own line starting MISMATCH: with expected, actual and evidence location."""

PREMISE_CHECK = """For each decisive input, check both what the source establishes and
whether it applies to the item and state being evaluated. Verify that link
before calculating. If the link fails, propagate the missing input through
dependent results. Follow any fallback specified by the task. Do not substitute
an example, previous state or similar item merely because it has a usable value."""

INDEPENDENT_CHECK = """Before opening proposed answers, derive the expected result or a
testable bound from the task and primary evidence. Record it in scratch.
Try to falsify the most consequential assumption using a plausible alternative,
boundary case or independent calculation. Check which conclusions change.
Report the strongest test, expected and observed results, and any unresolved
dependency. A missing prerequisite for a claimed result is a defect. A justified
statement that the evidence is insufficient can be a correct answer."""

ENGINEERING_NOTES = f"""Engineering playbook (general; the task text below always wins):
{PREMISE_CHECK}
Keep a short scratch list of assumptions that could change the answer. For each,
record the evidence or uncertainty, dependent outputs and a way to test it.
Check the highest-impact uncertainty first. Revisit dependent results after edits.
Keep scratch work out of the requested deliverables.

Phase 1 - Authority and spec-as-code. Read every input file that could matter
(PDF, .xlsx, .docx, .eml, drawings/CAD, data). Use the Chronological Authority
Map if given to trace revisions, and note file, sheet/page and date for each
input number.
{FORENSIC_AUDIT}
{VISION_NOTE}
Before designing, write an executable constraint suite `/tmp/spec_suite.py`
(scratch only, never in a deliverable folder): explicit assertions plus numeric
margin printouts for EVERY HARD safety/code/feasibility constraint, unit, load
case or scenario and required output path/format. Include a separate check for
any stated cost/objective bound. Print one PASS/FAIL line per check and a final
`N FAIL` count for the hard feasibility assertions.

Phase 2 - Feasible first. Solve in Python (numpy, scipy, pandas; explicit
units, no mental arithmetic). Include the model and sizing checks below in the
suite.
{INFEASIBILITY_RULE}
{ARTIFACT_ROUND_TRIP}
{SPATIAL_RULES}
Save a deliverable, then run `/tmp/spec_suite.py` until ALL hard constraints
pass in ALL scenarios (0 FAIL).

Phase 3 - Pareto parametric optimization (O').
Apply the Phase 2 infeasibility rule to optimization results.
{OPTIMIZATION}

Phase 4 - Assemble and audit. Build the deliverables at their exact required
paths (non-empty, valid format, no formula errors, no NaN/Inf), make numbers in
BOM, tables and memos match the code outputs, and re-run `/tmp/spec_suite.py`
one last time.
{GEOMETRY_AND_AUDIT}
{REGISTER_RULES}
{SCOPE_STATEMENTS}
{FINAL_CONSISTENCY}
{FINAL_REPLY}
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


def fix_instruction(defects: list[str], task: str = "") -> str:
  """Returns the one-shot repair request built from checker defects."""
  listing = "\n".join(f"- {d}" for d in defects)
  return (
      "An automatic check of the deliverables found these defects:\n"
      f"{listing}\n\n"
      "Repair exactly these files in place (regenerate them with code if"
      " needed), keep every other constraint of the original task satisfied,"
      " confirm each file now opens correctly, then reply with a one-paragraph"
      " summary of what you fixed."
      + ("\n\nOriginal task for reference:\n" + task if task else "")
  )


def verifier_instruction(
    original_instruction: str, worker_summary: str, authority_map: str = ""
) -> str:
  """Returns the fresh-context peer-review request (general, any discipline)."""
  return with_authority_map(f"""You are a skeptical Peer-Review Engineer with a fresh context. Another engineer
has finished the task below. Independently verify the work; do not trust their
summary and do not modify any deliverable.
{PREMISE_CHECK}
{INDEPENDENT_CHECK}

1. Re-read the original task and scan every project input file (PDF, .eml
   emails, .xlsx, .docx, drawings/CAD, data). Check the Chronological Authority
   Map (if given) for superseded revisions and missed requirements, edge-case
   scenarios or load cases.
{FORENSIC_AUDIT}
2. Open the final saved deliverable files in /output and the working directory.
   Never use the worker's generator or `/tmp/spec_suite.py` as proof of correctness.
   Byte-identical output can reproduce an error.
   Visually inspect key referenced drawing sheets with your own crops and questions.
{VISION_NOTE}
{GEOMETRY_FIXTURE}
3. Write and run a fresh independent `/tmp/verify_audit.py` from scratch in
   scratch space. Read the raw sources (emails, specs, spreadsheets, drawings)
   and final deliverable files directly. Derive expected results from source
   requirements without importing or rerunning the worker's code. Check:
   - Every hard constraint and gate across all applicable scenarios and load
     cases, plus any stated cost or objective bound.
   - Cross-file IDs, sheet and document ordering, revision counts and totals.
   - Prose-vs-table numeric consistency for every cost, delay or schedule day,
     penalty, count and elevation. Apply stated rules to the relevant items and
     flag contradictions, including nonzero cost or delay reported as zero.
   - Read final geometry from disk with an independent reader and verify
     source datums, extents, exclusions and applicable clearances.
   - If required, reconcile register rows against the independent assertions.
{REGISTER_CHECKS}
{SPATIAL_CHECKS}
{INFEASIBILITY_RULE}
Report any required model corrections and keep the verdict at FAIL until verified feasible.
{_OPTIMIZATION_GUARDS.format(audit_path="/tmp/verify_audit.py")}
{GEOMETRY_AND_AUDIT}
{SCOPE_STATEMENTS}
{FINAL_CONSISTENCY}
{AUDIT_REPORT}
4. Report open HOLDs and use `VERDICT: FAIL` while any hold remains.
   Any unresolved `FAIL` line from an independent check requires `VERDICT: FAIL`.
   Never dismiss an unresolved failure as sound or minor. Give the exact
   verdict line `VERDICT: PASS` or `VERDICT: FAIL`, then list concrete defects,
   affected scenarios and repair actions.

=== ORIGINAL TASK ===
{original_instruction}

=== WORKER SUMMARY (unverified) ===
{worker_summary or "(none)"}
""", authority_map)


def recheck_instruction(task: str, report: str, answer: str, amap: str) -> str:
  """Focus an isolated reviewer on the original failures and affected outputs."""
  return with_authority_map(f"""Read-only repair review. Do not edit any deliverable.
Reproduce each reported failure against the current saved files or answer using
the original inputs. Check dependent results for regressions. Ignore claims of
success and treat the report as hypotheses. Give a single VERDICT: PASS only
when each issue is resolved or disproved and you found no regression. Otherwise
give VERDICT: FAIL. Include concrete evidence for each conclusion.
{PREMISE_CHECK}
{AUDIT_REPORT}

=== TASK ===
{task}
=== ORIGINAL FINDINGS ===
{report}
=== ANSWER WHEN NO FILE IS AVAILABLE ===
{answer or "(inspect saved files)"}""", amap)


def focused_correction(task: str, report: str, amap: str) -> str:
  return with_authority_map(f"""A recheck found a remaining mismatch. Inspect the
current saved outputs against the original evidence. Limit edits to confirmed
mismatches and their dependencies. Preserve valid work and skip unrelated
optimization. Rerun the full checks and reopen affected outputs. Return a
self-contained final answer including any limitations.
{FINAL_CONSISTENCY}

=== ORIGINAL TASK ===
{task}
=== REVIEW HISTORY ===
{report}""", amap)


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
{ARTIFACT_ROUND_TRIP}
2. If utilization margins are loose or the design is over budget or
   over-conservative, run a parametric cost/objective optimization pass
   against the suite, keeping 100% hard-constraint compliance.
{OPTIMIZATION_GUARDS}
{SPATIAL_RULES}
{REGISTER_RULES}
{SCOPE_STATEMENTS}
{FINAL_CONSISTENCY}
3. Update all deliverables cleanly at their required paths, make memo/BOM
   numbers match the code, confirm each file opens correctly, and finish with
   a short summary of the verified margins.
""", authority_map)


def candidate_strategy_note(index: int) -> str:
  """Returns the strategy note that makes tournament candidate `index` differ."""
  if index == 1:
    return """=== CANDIDATE 1 STRATEGY: Conservative Code-First Engineer ===
Prioritize exhaustive requirement extraction and strict hard-constraint
compliance (G=1) across ALL load cases and scenarios. Build and pass the full
`/tmp/spec_suite.py` and independent Python cross-checks BEFORE optimizing the
objective; only then tighten the design, never at the expense of a constraint.
Another engineer works independently on the same task, so make your assumptions
explicit in `/tmp/constraints.md` (one line each: value, unit, source)."""
  if index == 2:
    return f"""=== CANDIDATE 2 STRATEGY: Independent Alternative & Optimization-First Engineer ===
Derive the problem completely from scratch. Challenge implicit assumptions and
edge-case definitions (boundary conditions, load combinations, revision
overrides, unit conventions), then establish feasibility before optimizing.
{OPTIMIZATION}
Another engineer works independently on the same task, so make your
assumptions explicit in `/tmp/constraints.md` (one line each: value, unit,
source)."""
  return ""


def tournament_judge_instruction(
    original_instruction: str,
    authority_map: str,
    candidates: list[dict],
    triage: str = "",
) -> str:
  """Returns the fresh-context Adversarial Tournament Judge & Synthesizer request.

  Args:
    original_instruction: The task's instruction exactly as the evaluator sent it.
    authority_map: Pre-scan inventory text, or "".
    candidates: One dict per candidate with `index`, `dir`, `summary` and `gate`
      (a list of format-gate defects, empty when clean, or None if the gate failed).
    triage: Verifier findings on candidate 1, or "".
  """
  blocks = []
  for c in candidates:
    gate = c.get("gate")
    if gate is None:
      gate_text = "gate failed"
    else:
      gate_text = "; ".join(str(g) for g in gate[:10]) if gate else "clean (no defects)"
    blocks.append(
        f"--- Candidate {c.get('index')}: files in {c.get('dir')}/ "
        f"(deliverables under {c.get('dir')}/files/<original absolute path>, "
        f"plus {c.get('dir')}/spec_suite.py and {c.get('dir')}/constraints.md) ---\n"
        f"checks.py format gate: {gate_text}\n"
        f"Summary (unverified): {c.get('summary') or '(none)'}"
    )
  listing = "\n\n".join(blocks) or "(no candidates)"
  if triage:
    listing += (
        "\n\n=== VERIFIER TRIAGE OF CANDIDATE 1 ===\n"
        "An independent reviewer flagged these gaps. Explicitly check EVERY one"
        " against the inputs, in both candidates and in the final deliverables,"
        " and state how each was resolved or why it is unfounded.\n"
        f"{triage}"
    )
  return with_authority_map(f"""You are an Adversarial Tournament Judge & Synthesizer with a fresh context. Two
engineers solved the task below independently; each candidate's deliverables
were moved out of the workspace into /tmp/cand_1/ and /tmp/cand_2/. The real
output locations (/output and the working directory) are now clean and YOU must
write the final deliverables there. Do not trust either summary.
{PREMISE_CHECK}
{INDEPENDENT_CHECK}

1. Re-read the original task and scan every project input file (PDF, .eml,
   .xlsx, .docx, drawings/CAD, data). Use the Chronological Authority Map (if
   given) to trace governing inputs.
{FORENSIC_AUDIT}
2. Compare Candidate 1 and Candidate 2 side by side: their deliverables and
   their /tmp/cand_*/spec_suite.py. Hunt for DISAGREEMENTS in assumptions,
   formulas, units, constraint coverage, scenarios, and objective/cost values.
   When a Requirements Register or Compliance Matrix is required, start from
   the deduplicated UNION of verified, source-cited requirements from Candidate 1
   AND Candidate 2. Preserve every distinct requirement and its citations even
   if one candidate is selected. Remove only demonstrably false or fabricated
   requirements and add any verified omissions.
   Aggressively consolidate overlapping or redundant rows so every distinct
   hard constraint family is represented within any stated row cap.
3. Cross-test Candidate 1 against Candidate 2's spec suite and vice versa. Write
   one unified `/tmp/judge_audit.py` (never in a deliverable folder) that
   independently resolves every disagreement from the inputs and tests EVERY
   hard safety, code and feasibility constraint in EVERY scenario or load case.
{ARTIFACT_ROUND_TRIP}
{GEOMETRY_AND_AUDIT}
{SPATIAL_RULES}
{REGISTER_RULES}
{SCOPE_STATEMENTS}
{FINAL_CONSISTENCY}
{VISION_NOTE}
4. Select the superior compliant candidate, or synthesize the best verified
   parts of both (e.g. stricter physics from one, tighter cost from the other).
   Build a unified `/tmp/spec_suite.py` for the selected design from the
   independently validated checks.
{OPTIMIZATION}
   Write the final verified deliverables to the exact required output paths in
   /output and the working directory: valid format, non-empty, no formula
   errors, no NaN/Inf, memo/BOM numbers matching the code. Never trade a hard
   constraint for the objective; re-run `/tmp/judge_audit.py` on the final files.
   If a register is required, verify the final register still covers the union.
5. State which candidate or synthesis you selected and why. Report the
   verified margins across all hard constraints.
{FINAL_REPLY}

=== CANDIDATES ===
{listing}

=== ORIGINAL TASK ===
{original_instruction}
""", authority_map)
