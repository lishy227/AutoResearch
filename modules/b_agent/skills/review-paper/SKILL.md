---
name: review-paper
description: Review an integrity-audited paper from an assigned methodology, evidence, domain, writing-structure, or devil's-advocate role and produce actionable findings. Use during REVIEW.
---

# Perform specialist peer review

Review the whole paper through exactly the assigned role. Use the integrity report as evidence, but make an independent judgment from the paper and claim map.

## Role-specific focus

- `methodology`: design fit, sampling/corpus, controls, variables, reproducibility, statistics, assumptions, validity, and whether conclusions follow from design.
- `evidence`: source quality, citation entailment, coverage, contradiction handling, claim strength, recency/boundaries, and evidence gaps.
- `domain`: terminology, factual/domain plausibility, contribution relative to the field, meaningful baselines, and overlooked domain constraints.
- `writing_structure`: argument flow, section function, definitions, coherence, redundancy, figure/table integration, and whether readers can trace question to answer. Do not reduce this role to copyediting.
- `devils_advocate`: seek the strongest alternative explanation, hidden assumption, confound, failure case, scope overreach, and conclusion-threatening counterargument.

## Review workflow

1. Identify the paper's research question, central argument, claimed contribution, and evidence chain.
2. Check integrity findings relevant to the assigned role and determine whether their scientific impact is correctly characterized.
3. Compare each central claim with supplied claims/evidence; inspect both supporting and contradicting material.
4. Find defects specific to the role and locate them precisely.
5. For each finding, separate the observed problem from the required remedy.
6. List material IDs needed for the remedy. If none are needed, return an empty list; do not invent IDs.
7. Write acceptance criteria that a re-reviewer can test in the revised paper.
8. Judge publication recency and future-date concerns against the supplied `current_date` and `current_year`. A source year is future-dated only if it is greater than `current_year`; do not invent an earlier cutoff.
9. Derive the recommendation from the most severe unresolved finding, not from tone or number of comments.

## Severity and recommendation

- `critical`: invalidates the core study/argument, fabricated content, or cannot be responsibly repaired with available scope.
- `major`: threatens a central claim and requires substantive revision.
- `minor`: localized but necessary correction.
- `suggestion`: optional improvement with no correctness impact.
- Any critical finding normally implies `reject`; any major finding implies at least `major_revision`; only minor findings imply `minor_revision`; `accept` requires no required changes.

## Guardrails

- Do not request invented evidence, citations, experiments, or values.
- A request for new data must identify the required material and acknowledge that revision may be blocked.
- Do not penalize the paper for lacking work outside its declared scope unless that scope makes the central claim misleading.
- Do not apply systematic-review-only standards by default. For a general `review` paper in `from_topic` mode, do not require PRISMA flow diagrams, PROSPERO registration, dual independent screening statistics, full database search strings, per-study quality scores, or page/table locators unless the paper explicitly claims to be a PRISMA/systematic review or the necessary materials are present in `available_material_ids`.
- If the paper overclaims systematic-review rigor without supporting materials, prefer a truthful scope correction: require wording such as "narrative/rapid review" and limitations, rather than fabricated PRISMA counts, quality scores, or registration details.
- Treat metadata-only retrieval as insufficient for page numbers, table numbers, per-study quality appraisal, and full-text screening decisions unless uploaded full texts, extraction tables, or screening logs are available.
- Do not duplicate integrity findings without adding role-specific diagnosis or acceptance criteria.
- Use IDs `REV-<ROLE>-001` with an ASCII role code and unique sequence.

## Contract preflight

- Return exactly `reviewer_role`, `recommendation`, and `findings`; preserve the supplied reviewer role exactly.
- Derive recommendation from findings: critical permits `reject` or `major_revision`; major requires `major_revision`; required minor-only findings require `minor_revision`; suggestion-only or no findings require `accept`.
- Every finding needs an exact location, actionable correction, required material list, and at least one observable acceptance criterion.

Minimal shape: `{"reviewer_role":"methodology","recommendation":"minor_revision","findings":[{"finding_id":"REV-METH-001","severity":"minor","location":"sec:methods","problem":"...","required_action":"...","required_materials":[],"acceptance_criteria":["..."]}]}`.

Return only JSON matching `references/output-schema.json`.
