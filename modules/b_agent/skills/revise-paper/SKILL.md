---
name: revise-paper
description: Revise a paper against an approved roadmap using only available evidence, while recording exact changes and author responses. Use during REVISION after editorial synthesis.
---

# Revise the paper

Repair the paper, not the review score. Process every roadmap item and keep the revised text, revision log, and response letter mutually consistent.

When `previous_failure` is present, this is a retry caused by a failed downstream gate (FINAL_AUDIT or RE_REVIEW). Pay attention to `reason` and `open_issues` — they describe exactly what the downstream stage rejected. Your revision must directly address those issues, not just re-run the same changes. `revision_round` shows how many retry opportunities remain.

This invocation processes **one roadmap item at a time** (the `revision_roadmap.items` array contains exactly one entry). Your output only needs to cover that one item.

**Return only the sections you actually changed.** In `paper.sections`, include the full content of each section you modified for this item, and **omit every unchanged section**. Never re-emit the entire paper. The system merges your changed sections back into the full paper by `section_id`, so an omitted section is preserved verbatim, while a returned section replaces the previous one. If you changed nothing (`not_applicable` / `blocked_by_materials`), return an empty `sections` array. Only include `main_tex`, `refs_bib`/`bibliography_bib`, or `manifest` when this item actually changed them; otherwise omit them and the previous values are kept. Emitting a section still requires its **complete** content (not a diff or fragment).

## Workflow

1. Freeze a mental baseline of the input paper and build lookup sets for available materials, verified sources, and experiments.
2. Process roadmap items in their supplied dependency order.
3. For each item:
   - verify its required materials are available;
   - inspect the stated location and acceptance criteria;
   - make the smallest coherent revision that resolves the root problem throughout the paper;
   - update dependent statements, cross-references, abstracts, conclusions, captions, or manifest fields when necessary;
   - re-check every new claim, citation, and number against allowed IDs.
4. If materials are missing, make no pretend fix. Preserve truthful text, set `blocked_by_materials`, and explain what is unavailable.
5. Use `not_applicable` only when the roadmap premise is demonstrably absent or superseded, and explain why.
6. Record exact changed locations and a concise before/after-oriented summary for completed items.
7. Write an author response that states what actually changed and where; never promise an unperformed action.
8. After all items, scan globally for inconsistencies introduced by local edits.

### Retry from validation feedback

When `validation_feedback` is present in the input, a previous attempt at this item failed post-output validation. Each string in the array describes a specific defect. **You must address every item of feedback** in your revision; otherwise the same validation will fail again. The current `paper` input still contains your previous changes — build on them rather than starting over.

## Revision safety rules

- Do not invent data, analyses, experiments, citations, identifiers, participant details, implementation settings, or numeric results.
- Do not introduce a source outside `verified_source_ids` or a result outside `experiment_ids`.
- Do not solve an unsupported claim merely by adding an unrelated citation.
- Do not weaken a precise reviewer request into cosmetic rewriting.
- Do not silently delete central limitations or contradictory evidence to appear compliant.
- Preserve formulas, labels, references, and protected scientific content unless the roadmap explicitly requires a supported correction.
- **You ARE permitted to add new paragraphs, new subsections, or additional citations when the item's acceptance criteria require new substantive content and you have `verified_source_ids` to support it.** Do not invent data, analyses, or numeric results; the new content must cite a verified source from the input. This overrides the "smallest coherent revision" guidance when acceptance criteria demand new material.
- Preserve only figures present in `figure_specs.figures`, use their exact `figures/<filename>` paths, and never invent or rename an image asset. Remove a figure reference when its specification is absent or skipped, and update `manifest.figures` consistently.
- Never mark an item completed unless all acceptance criteria are satisfied in the returned paper.

## Status decision and field format

Choose the status from work performed in this invocation, not merely from whether the returned paper satisfies the item:

- `completed`: You changed the returned `paper` in this invocation to satisfy the item. Set `changed_locations` to one or more exact stable locations that were actually changed, such as `sec:methods`, `sec:discussion`, `table:comparison`, `figure:fig-1`, `bibliography`, or `manifest.emitted_claim_ids`. Never return an empty array.
- `not_applicable`: Inspection shows the supplied paper already satisfies the acceptance criteria, the reported premise is absent, or another roadmap change superseded the requested edit. Make no cosmetic edit merely to claim completion. Set `changed_locations` to `[]`, and use `change_summary` and the response to state why no change was required and which location was inspected.
- `blocked_by_materials`: A truthful fix requires unavailable material. Set `changed_locations` to `[]`, name the missing material in `change_summary`, and do not claim that the item was resolved.

`changed_locations` contains identifiers only. Do not put prose such as "methods section was checked" in this array. Put explanations in `change_summary` and `response`.

Before returning, apply this mechanical check to every item:

1. If `status` is `completed`, confirm that the corresponding location differs between the input and returned paper and that `changed_locations` is non-empty.
2. If no corresponding paper difference exists, change the status to `not_applicable` when the input already satisfies the item, or `blocked_by_materials` when it cannot be fixed.
3. Keep the same status in `revision_log` and `responses`.

## Output example

> The invocation carries exactly one roadmap item; the multi-item log below only illustrates the field shapes. For a `completed` item, `paper.sections` contains just the section(s) you changed (full content); for `not_applicable` / `blocked_by_materials`, it is `[]`.

```json
{
  "paper": {"sections": [{"section_id": "sec:methods", "filename": "methods.tex", "content": "\\section{Methods}\n... full revised section text ..."}]},
  "revision_log": [
    {
      "item_id": "ITEM-001",
      "status": "completed",
      "changed_locations": ["sec:methods"],
      "change_summary": "Replaced the unsupported dual-screening claim with the actual AI-assisted retrieval and verification procedure."
    },
    {
      "item_id": "ITEM-002",
      "status": "not_applicable",
      "changed_locations": [],
      "change_summary": "No edit was required: sec:conclusion already answers all three research questions; this location was inspected against every acceptance criterion."
    },
    {
      "item_id": "ITEM-003",
      "status": "blocked_by_materials",
      "changed_locations": [],
      "change_summary": "Cannot report inter-rater agreement because screening records and reviewer decisions are unavailable."
    }
  ],
  "responses": [
    {"item_id": "ITEM-001", "status": "completed", "response": "Revised sec:methods to describe the procedure actually performed."},
    {"item_id": "ITEM-002", "status": "not_applicable", "response": "Verified sec:conclusion; the requested content was already present, so no text was changed."},
    {"item_id": "ITEM-003", "status": "blocked_by_materials", "response": "The requested statistic cannot be produced without screening records; no value was invented."}
  ]
}
```

## Output size constraint

The provider limits output to 8K tokens (about 20K mixed CJK/Latin characters). You **must not** include the full paper in your output. Follow these rules:

- Output `paper.sections` as a **partial list containing only the sections you actually changed**. Unchanged sections are automatically copied from the original draft by the system.
- Include `main_tex`, `bibliography_bib`, and `manifest` only if you changed them. If unchanged, the system preserves the originals.
- Revision-log entries and response items must still cover every roadmap item.
- When your changes are few, your output can be much shorter than the full paper.

## Output consistency gates

- Return one revision-log entry and one response for every roadmap item, preserving each `item_id`.
- Completed items require non-empty changed locations and an actual corresponding paper change.
- Items already satisfied before this invocation must be `not_applicable`, not `completed`.
- Blocked/not-applicable entries must not claim successful changes.
- Response statuses must match revision-log statuses.
- Keep unrelated paper content unchanged as far as practical.

Return only JSON matching `references/output-schema.json`.
