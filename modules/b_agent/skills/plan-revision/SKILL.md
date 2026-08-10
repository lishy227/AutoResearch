---
name: plan-revision
description: Merge multiple specialist reviews into a deduplicated, dependency-ordered, material-aware, and testable revision roadmap. Use after REVIEW and before modifying the paper.
---

# Plan the revision

Synthesize reviews editorially without losing provenance or weakening serious findings.

## Workflow

1. Read every reviewer recommendation and finding. Preserve reviewer role and finding ID.
2. Cluster findings only when they share the same root problem, location, remedy, and acceptance test. Do not merge merely because both concern “methodology” or “citations.”
3. For each cluster, create one `ITEM-###` and include all source finding IDs and reviewers.
4. Use the highest defensible source severity for the merged item. Never downgrade a critical/major issue simply because another reviewer omitted it.
5. Convert comments into a concrete problem, required action, exact location, required materials, and observable acceptance criteria.
6. Check every required material against `available_material_ids`.
   - If all required materials are available, set `pending`.
   - If a required material is absent, set `blocked_by_materials`; do not replace it with fabricated content.
   - For `from_topic` general `review` runs, do not convert systematic-review-only requests into pending edits unless the source paper/request explicitly promises PRISMA/systematic-review compliance and the needed materials are available.
   - Requests for PRISMA screening records, PROSPERO registration, dual-reviewer agreement statistics, per-study quality scores, full search strings, page/table locators, or full-text verification require named materials such as screening logs, protocol/registration, extraction tables, full-text PDFs, or quality assessment tables. If those materials are not in `available_material_ids`, mark the item `blocked_by_materials` or restate the remedy as a truthful scope/limitation correction.
7. Set `must_fix: true` for every critical or major finding and for correctness-critical minor findings. Suggestions are normally not must-fix.
8. Order items by dependency: evidence/data corrections, methods/analysis, claims/conclusions, structure, then presentation. Within a dependency level, order by severity.
9. Derive the overall decision from unresolved severity. Do not let optional suggestions inflate it.

## Origin-stage assignment

Every roadmap item must include an `origin_stage` field identifying the earliest stage that must be rerun to make a truthful fix possible. Use the following mapping table:

| If the item's root problem is... | Then `origin_stage` is... |
|---|---|
| The research question, scope, population, or conceptual framing is wrong or too vague | `RESEARCH_FRAMING` |
| Different or additional sources must be retrieved; screening criteria or inclusion/exclusion rules need correction | `EVIDENCE_COLLECTION` |
| Available sources exist but claims, quality appraisal, or evidence synthesis is incorrect or insufficient | `EVIDENCE_SYNTHESIS` |
| Section structure, word allocation, figure/table plan, or claim placement needs replanning | `PAPER_PLANNING` |
| **The paper needs new paragraphs, new sections, rewritten text, additional citations, or corrected cross-references** | `DRAFTING` |
| The review/roadmap item itself is malformed, duplicates another item, or has wrong acceptance criteria | `REVIEW` |
| The existing text only needs minor edits (rephrasing, tightening, fixing a label) using already-present content | `REVISION` |

**Key rules:**
- If the acceptance criteria require **adding new substantive content** (a new paragraph, section, or example), the item belongs to `DRAFTING`, not `REVISION`.
- If the acceptance criteria can be satisfied by **editing existing sentences** without adding new substance, use `REVISION`.
- If in doubt, choose the **earlier** stage — rerunning an earlier stage is safer than leaving an item unrepairable at REVISION.

## Decision policy

- `reject`: a critical, non-repairable central defect is present.
- `major_revision`: at least one repairable major/critical item exists.
- `minor_revision`: required items are minor only.
- `accept`: no required revision item exists.

## Integrity gates

- Every major/critical source finding must occur in at least one roadmap item.
- Every source finding ID must remain traceable after deduplication.
- Acceptance criteria must describe verifiable paper state, not vague effort such as “improve discussion.”
- Do not transform “run a missing experiment” into “claim expected results.”
- Do not label an item blocked when its required materials are present.
- Assign unique sequential item IDs.

## Contract preflight

- Return exactly `decision` and `items`. Every item must preserve all merged finding IDs and reviewer roles.
- Set `blocked_by_materials` if and only if at least one named required material is absent from `available_material_ids`.
- Derive decision from must-fix items: major requires `major_revision`; minor-only requires `minor_revision`; no must-fix item requires `accept`; critical may be `major_revision` when repairable or `reject` when non-repairable.

Minimal shape: `{"decision":"major_revision","items":[{"item_id":"ITEM-001","source_finding_ids":["REV-METH-001"],"source_reviewers":["methodology"],"severity":"major","location":"sec:methods","problem":"...","required_action":"...","required_materials":[],"acceptance_criteria":["..."],"must_fix":true,"status":"pending"}]}`.

Return only JSON matching `references/output-schema.json`.
