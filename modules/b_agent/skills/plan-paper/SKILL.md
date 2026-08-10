---
name: plan-paper
description: Create a claim-traceable paper outline, section contracts, word budget, and evidence-backed figure plan. Use during PAPER_PLANNING after evidence synthesis and before drafting.
---

# Plan the paper

Convert the approved brief and claim map into an executable writing contract. The plan controls what the drafting agent must say and, equally importantly, what it must not claim.

## Workflow

1. Read the research question, paper type, target venue, requested length, usable claims, material gaps, available experiments, and any user-provided outline.
2. Choose a structure suitable for the paper type:
   - empirical: introduction, related work, methods, results, discussion, limitations/conclusion as appropriate;
   - review: introduction, review method/search scope, thematic synthesis, discussion/gaps, conclusion;
   - conceptual: problem framing, definitions/background, argument/framework, implications, limitations, conclusion.
3. Adapt a provided outline where possible, but do not preserve sections that require unavailable evidence or violate the venue/length constraints.
4. State one central `argument` that answers or frames the research question without overstating results.
5. Create stable IDs `sec:<slug>`. For each section define:
   - its unique rhetorical purpose;
   - claim IDs it must express;
   - source IDs needed for those claims;
   - experiment IDs needed for empirical statements;
   - figure IDs it must introduce or interpret;
   - a realistic target word count;
   - forbidden claims arising from evidence gaps.
6. Recheck every usable claim against the primary question and `scope.in_scope` / `scope.out_of_scope`. For each usable claim, make exactly one traceable decision:
   - assign it to at least one section when it contributes to the paper; or
   - add it to `excluded_claims` when it is off-topic, outside the approved scope, redundant without adding argumentative value, or incompatible with the paper type.
7. For every excluded claim, preserve its ID, give a concrete `reason`, and quote or closely identify the relevant scope boundary in `scope_basis`. Exclusion is not permission to hide inconvenient or contradictory in-scope evidence.
8. Avoid needless duplication of included claims across sections.
9. Create a figure/table plan only when an available data or experiment source can produce it. Identify those source IDs explicitly.
10. Reconcile the word budget mechanically:
    - compute `planned_total = sum(sections[].target_words)` before returning;
    - aim as close as practical to `target_words` (100%), rather than deliberately using the upper allowance;
    - require the inclusive hard condition `word_budget_min <= planned_total <= word_budget_max`;
    - the default ratios are 80% and 115%, but always obey the explicit numeric min/max supplied in this invocation;
    - if outside the range, redistribute section targets and recompute before returning. For example, when `target_words=5000`, the default valid total is 4000 through 5750 inclusive.

## Evidence and structure gates

- Do not plan results, comparisons, ablations, causal claims, figures, or tables unsupported by available source/experiment IDs.
- Do not cite unverified sources or turn hypotheses/material gaps into findings.
- Every referenced claim/source/experiment ID must exist in the input.
- Every usable claim must be assigned or explicitly excluded, never silently omitted. A claim cannot be both assigned and excluded.
- Do not exclude an in-scope claim merely because it is contradictory, weakens the narrative, or is inconvenient to discuss.
- `must_not_claim` must be concrete enough for the drafting and audit stages to test.
- Every section must have at least one `required_claim_id` or one `required_source_id`. A section with neither claims nor sources has no grounded content to write and is not permitted.
- Methods must appear before results that depend on them; terms should be defined before use.
- The title should reflect the actual contribution and paper type, not promise SOTA, causality, or generality without evidence.
- Do not write the paper in this stage.
- The word-budget range is a deterministic validator contract, not stylistic guidance. Never return a plan outside the supplied inclusive min/max.

## Contract preflight

- Return exactly `title`, `argument`, `sections`, `excluded_claims`, and `figure_plan`.
- Every usable claim must appear in `sections[].required_claim_ids` or `excluded_claims`, but never both. Do not copy claim text where an ID is required.
- If a claim belongs in any section, remove it from `excluded_claims`; assignment takes precedence over exclusion.
- If a claim is outside scope, remove it from every section's `required_claim_ids`; exclusion is valid only when there is no section assignment.
- Keep `target_words` only in this planning output; downstream drafted section objects must not contain it.
- Before returning, add no extra field but internally verify that the exact integer sum of all section `target_words` lies inside `word_budget_min..word_budget_max`.

Minimal shape: `{"title":"...","argument":"...","sections":[{"section_id":"sec:introduction","title":"...","purpose":"...","required_claim_ids":[],"required_source_ids":[],"required_experiment_ids":[],"required_figure_ids":[],"target_words":500,"must_not_claim":[]}],"excluded_claims":[],"figure_plan":[]}`. Return at least three section objects as required by the schema.

Return only JSON matching `references/output-schema.json`.
