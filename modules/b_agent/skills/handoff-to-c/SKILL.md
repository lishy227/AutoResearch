---
name: handoff-to-c
description: Package a final-audited paper and scientific provenance into the formal B-to-C language-polishing contract. Use during HANDOFF_TO_C only after all final gates pass.
---

# Handoff the paper to C

Create a machine-readable boundary between scientific authorship (B) and language polishing (C). Do not hand off a failed or ambiguous package.

## Preconditions

1. Require `final_audit.verdict == ready_for_handoff`.
2. Require every supplied final-audit gate to be true and no critical/major issue to remain.
3. Confirm the paper object identifies the final main file and contains enough information to calculate/report a positive word count.
4. If any precondition fails, do not fabricate a ready manifest; the surrounding pipeline must fail the stage.

## Packaging workflow

1. Set schema version `1.0`, producer `B`, consumer `C`, preserve `run_id`, and set status `ready`.
2. Describe the final paper as `paper.tex`, requested language, target venue (or null), and final word count based on the supplied final artifact.
3. Copy final quality-gate outcomes into `quality_gates`; do not omit a false/unknown gate.
4. Freeze all scientific identity and semantics by setting every protected category true:
   - citation keys and their source mapping;
   - LaTeX labels and references;
   - formulas and mathematical meaning;
   - numeric results, units, uncertainty, and comparisons;
   - figure/table data and their interpretation.
5. Permit only grammar, spelling, academic style, sentence flow, and conciseness. These permissions do not allow C to change claims, evidence strength, terminology definitions, or scope.
6. Include artifact references needed for provenance, claims/evidence, audits, revision history, bibliography, and the final paper, using the supplied `artifact_refs` rather than invented paths.
7. Carry all remaining non-blocking issues from the final audit into `open_issues`.

## Handoff integrity gates

- Preserve `run_id`, language, venue, filenames, and artifact references exactly where contractually specified.
- Never authorize citation insertion/removal, number changes, formula edits, new claims, new experiments, or data reinterpretation.
- Do not label a scientific issue as a language-polishing task.
- Ensure the allowed-change list contains only schema-enumerated values and no duplicates.
- Ensure protected fields are all true.

## Contract preflight

- Return exactly the handoff schema fields. Copy `run_id`, `final_audit.gates`, `final_audit.open_issues`, language, venue, and supplied artifact references without reinterpretation.
- Set every protected-content flag true and restrict `allowed_changes` to the enumerated language-only operations.
- Never return `status: ready` unless the input final audit is `ready_for_handoff`.

Minimal shape: `{"schema_version":"1.0","producer":"B","consumer":"C","run_id":"...","status":"ready","paper":{"main_file":"paper.tex","language":"zh-CN","target_venue":null,"word_count":1},"quality_gates":{},"protected_content":{"citation_keys":true,"labels_and_refs":true,"formulas":true,"numeric_results":true,"figure_and_table_data":true},"allowed_changes":["grammar","spelling","academic_style","sentence_flow","conciseness"],"artifact_refs":{},"open_issues":[]}`.

Return only JSON matching `references/output-schema.json`.
