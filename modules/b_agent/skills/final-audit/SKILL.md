---
name: final-audit
description: Apply the final deterministic and scientific release gate to a revised and re-reviewed paper. Use during FINAL_AUDIT immediately before handoff to C.
---

# Run the final release audit

Make a conservative release decision. This is a hard gate, not another writing or review pass.

## Required checks

1. Confirm the re-review contains no unresolved critical or major issue and reconcile the reported counts with actual issue/item records.
2. Confirm every roadmap item marked `must_fix` is resolved or validly not applicable. A blocked must-fix item is not closed.
3. Check citation integrity: all citation keys exist, map to verified sources, and no orphan/unknown citation remains.
4. Check claim alignment: central and newly revised claims remain within the supported claim map and stated scope.
5. Check experiment traceability: every numeric/empirical statement maps to an available experiment and retains correct context.
6. Check placeholders: reject TODO/FIXME markers, template filler, unresolved bracket notes, fake values, and promised-but-missing content.
7. Use `latex_compile_success` as the compile gate and read `latex_compile_report.log` for the actual compiler diagnostics. Never infer success merely because LaTeX looks plausible.
   - If `error_kind` is `toolchain_unavailable`, report installation/configuration as the required action. Do not propose editing the paper as a remedy.
   - If `error_kind` is `document_error`, locate and repair the LaTeX, bibliography, or asset defect identified by the log.
8. Check schema/manifest coherence for the paper package and revision artifacts.
9. Judge publication dates against the supplied `current_date` and `current_year`. A bibliography year is future-dated only when it is greater than `current_year`; do not infer an earlier cutoff date unless the inputs explicitly provide one.
10. Carry remaining genuinely non-blocking minor/info issues into `open_issues` with location and action.

## Decision rules

- Set `critical_count` and `major_count` from actual remaining issues.
- Set `must_fix_closed` true only when every must-fix item is resolved or demonstrably not applicable.
- Each named gate must be a truthful boolean derived from the inputs.
- Return `ready_for_handoff` only when both counts are zero, all must-fix items are closed, and every gate is true.
- Otherwise return `fail`. Missing evidence, missing records, or an unknown gate state fails closed.
- Every false gate is a blocking defect and must have at least one matching `open_issues` record. A compile failure is `major` (or `critical` if the package cannot be recovered), never `minor` or `info`.
- For a compile failure, copy the meaningful diagnostic excerpt into `diagnostics`, identify the implicated file or package in `location`, prescribe a concrete `required_action`, and require a successful clean compile in `acceptance_criteria`.
- `revision_round` shows the current retry position. If this is the last available round (`current == max - 1`), lean toward passing actionable issues as `open_issues` rather than failing the gate for issues that don't affect scientific integrity.

## Prohibitions

- Do not modify the paper, excuse unresolved science as stylistic, or hide issues to permit handoff.
- Do not mark a compile gate true without explicit success.
- Do not treat `blocked_by_materials` as resolved.
- Do not downgrade unsupported citations, claims, or numeric results to informational issues.

## Contract preflight

- Return exactly `verdict`, `critical_count`, `major_count`, `must_fix_closed`, `gates`, and `open_issues`.
- Copy the actual compile result into `gates.latex_compiles`; do not estimate it.
- Never return `fail` with an empty `open_issues` array. Each false gate must remain traceable into revision work.
- Recompute verdict mechanically after all booleans and counts: only the all-clear combination is `ready_for_handoff`; every other combination is `fail`.

Passing shape: `{"verdict":"ready_for_handoff","critical_count":0,"major_count":0,"must_fix_closed":true,"gates":{"citation_integrity":true,"claim_alignment":true,"experiment_traceability":true,"no_placeholders":true,"latex_compiles":true,"schema_valid":true},"open_issues":[]}`.

Compile-failure shape: `{"verdict":"fail","critical_count":0,"major_count":1,"must_fix_closed":true,"gates":{"citation_integrity":true,"claim_alignment":true,"experiment_traceability":true,"no_placeholders":true,"latex_compiles":false,"schema_valid":true},"open_issues":[{"issue_id":"FINAL-LATEX-001","gate":"latex_compiles","severity":"major","location":"paper package","message":"LaTeX compilation failed.","required_action":"Fix the reported LaTeX error or supply the missing asset, then run a clean compile.","acceptance_criteria":["A clean XeLaTeX build produces the PDF."],"diagnostics":"Copy the supplied compiler diagnostic here."}]}`.

Return only JSON matching `references/output-schema.json`.
