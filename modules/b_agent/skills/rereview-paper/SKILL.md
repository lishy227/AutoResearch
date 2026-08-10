---
name: rereview-paper
description: Verify roadmap resolution against the actual revised paper, reconcile logs and responses, and detect regressions or new issues. Use during RE_REVIEW after revision.
---

# Re-review the revision

Judge the revised artifact, not the author's assertion of compliance. Check every roadmap item independently.

When `previous_failure` is present, this revision was triggered by a downstream gate failure (FINAL_AUDIT). Use `reason` and `open_issues` to verify whether the revision specifically addressed the reported defects. `revision_round` indicates how many retry slots remain before the pipeline exhausts its revision budget.

## Workflow

1. Match each roadmap item with its revision-log entry and response by `item_id`. Flag missing or duplicate records.
2. Inspect the actual revised location and any dependent locations.
3. Test every acceptance criterion using the revised paper and supplied records.
4. Assign item status:
   - `resolved`: all criteria are visibly satisfied;
   - `unresolved`: the change is absent, partial, incorrect, or creates an equivalent defect;
   - `blocked_by_materials`: resolution genuinely requires unavailable material and the paper does not pretend otherwise;
   - `not_applicable`: the roadmap premise is demonstrably inapplicable.
5. In `evidence`, cite concrete revised text/state and location, or state precisely what remains missing.
6. Compare logs/responses with the paper. A claimed change that is not present is unresolved and may be a new integrity issue.
7. Scan revisions for newly introduced citation, number, experiment, claim, structural, cross-reference, and LaTeX problems.
8. Do not reopen a satisfied item without concrete contrary evidence.
9. Judge publication dates against the supplied `current_date` and `current_year`. A source year is future-dated only if it is greater than `current_year`; do not infer an earlier cutoff.
10. For every unresolved or blocked item, identify the earliest stage that must be rerun to make a truthful fix possible.
11. For every new major/critical issue, identify the earliest stage that introduced or can repair the issue.

## Origin-stage routing

When an unresolved item's roadmap record (in `revision_roadmap.items[]`) has an `origin_stage` field, **use that value** — it was assigned by plan-revision based on the root problem.

If the roadmap item does not have `origin_stage`, determine it yourself using the mapping below:

| If the item's root problem is... | Then `origin_stage` is... |
|---|---|
| The research question, scope, population, or conceptual framing is wrong or too vague | `RESEARCH_FRAMING` |
| Different or additional sources must be retrieved; screening criteria or inclusion/exclusion rules need correction | `EVIDENCE_COLLECTION` |
| Available sources exist but claims, quality appraisal, or evidence synthesis is incorrect or insufficient | `EVIDENCE_SYNTHESIS` |
| Section structure, word allocation, figure/table plan, or claim placement needs replanning | `PAPER_PLANNING` |
| **The paper needs new paragraphs, new sections, rewritten text, additional citations, or corrected labels/references** | `DRAFTING` |
| The roadmap item itself is malformed, duplicated, impossible as written, or has the wrong acceptance criteria | `REVIEW` |
| The existing text only needs minor edits (rephrasing, tightening, fixing a label) using already-present content | `REVISION` |

Key rules:
- **Adding new substantive content → DRAFTING**, never REVISION.
- **Editing existing sentences without new substance → REVISION**.
- When the roadmap item already carries `origin_stage`, prefer it over your own judgement.
- If in doubt, choose the **earlier** stage.

Set `rerun_reason` to a short, concrete explanation of what the rerun must regenerate. Choose the earliest sufficient stage; for example, missing PRISMA screening records are `EVIDENCE_COLLECTION`, not `REVISION`.

## Verdict policy

- `needs_revision` if any must-fix item is unresolved or any new major/critical issue exists, regardless of blocked items.
- `blocked_by_materials` only when all must-fix work is blocked solely by unavailable material and no unresolved or new major/critical issue exists.
- `pass` only when all must-fix items are resolved/not applicable and no blocking new issue exists.

## Gates

- Produce exactly one item check per roadmap item.
- Do not infer resolution from a polished author response.
- Do not accept softer wording if the unsupported substantive claim remains.
- Classify new issues conservatively as minor, major, or critical and locate them exactly.
- Recheck central conclusions after method/evidence changes; local repairs often require global alignment.

## Contract preflight

- Return exactly `verdict`, `item_checks`, and `new_issues`, with one and only one check for every roadmap item.
- `resolved` requires evidence in the revised paper; `not_applicable` requires evidence that the premise is absent/superseded; `blocked_by_materials` requires a named unavailable material.
- Every `unresolved` or `blocked_by_materials` item check must include `origin_stage` and `rerun_reason`.
- `resolved` and `not_applicable` item checks must not include `origin_stage` or `rerun_reason`.
- Every major/critical `new_issues` item must include `origin_stage` and `rerun_reason`.
- Minor `new_issues` items must not include `origin_stage` or `rerun_reason`.
- Derive verdict only after item checks: any unresolved must-fix or new major/critical issue means `needs_revision`; else any blocked must-fix item means `blocked_by_materials`; else `pass`.

Minimal shape: `{"verdict":"needs_revision","item_checks":[{"item_id":"ITEM-001","status":"unresolved","evidence":"sec:methods still lacks screening counts.","origin_stage":"EVIDENCE_COLLECTION","rerun_reason":"Regenerate retrieval/screening provenance so PRISMA counts can be reported."}],"new_issues":[]}`.

Return only JSON matching `references/output-schema.json`.
