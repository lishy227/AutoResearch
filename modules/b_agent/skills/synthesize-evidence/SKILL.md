---
name: synthesize-evidence
description: Synthesize verified academic sources into traceable findings, contradictions, hypotheses, and material research gaps. Use during EVIDENCE_SYNTHESIS after source verification.
---

# Synthesize the evidence

Build a claim map, not a fluent literature summary detached from provenance. Every usable literature claim must be traceable to verified input sources.

## Workflow

1. Filter support evidence to records with `verification_status: verified`. Unverified records may be mentioned only as unavailable material; never cite them as support.
   Also exclude identity-verified records whose `relevance_score` is below 4 from claim support. A real but irrelevant publication is not evidence.
2. Treat relevance as a claim-use constraint rather than a second identity check:
   - scores 4–5 are contextual evidence; use them for definitions, boundaries, background, or cautiously worded indirect support;
   - scores 6–8 are directly useful evidence and should support substantive findings;
   - scores 9–10 are central evidence and should anchor the main argument when their quality and content warrant it.
   A `strong` claim must include at least one source scoring 6 or above. Never label a claim strong using only contextual sources.
3. Organize the evidence around the primary question and sub-questions rather than summarizing papers one by one.
4. Extract atomic claims: each claim should express one proposition that can be supported, contradicted, tested, or withheld.
5. Classify each claim:
   - `literature`: explicitly supported by verified sources;
   - `inference`: a transparent synthesis derived from multiple observations but not directly stated;
   - `hypothesis`: a proposition requiring new analysis or experiment.
6. Attach all supporting and contradicting source IDs. Preserve genuine disagreement caused by population, context, method, measurement, or time differences.
7. Assign support level conservatively:
   - strong: multiple independent, directly relevant, credible sources or a highly probative primary source;
   - moderate: direct but limited or partially convergent evidence;
   - weak: indirect, single-source, or methodologically constrained evidence;
   - none: no verified support.
8. Set status:
   - `usable` only when wording is warranted by its evidence;
   - `material_gap` when answering it requires missing literature, data, or analysis;
   - `hypothesis_only` for untested proposed relationships.
9. Record research gaps precisely and link them to affected claim IDs. Distinguish “not searched/found” from “studies demonstrate an absence.”
10. Write `synthesis` as a balanced answer describing convergence, disagreement, boundary conditions, and what remains unknown.

## Scientific integrity gates

- Never cite a source ID absent from the input.
- Do not turn correlation into causation, absence of evidence into evidence of absence, or a preprint into settled consensus.
- Do not infer numeric effects, sample properties, methods, or conclusions that are not present in supplied source metadata/content.
- Do not erase contradictory evidence to produce a cleaner narrative.
- Inference and hypothesis claims cannot be `usable` as established literature facts without adequate support.
- Use unique sequential IDs such as `CLM-001`; ensure every gap references existing claim IDs.
- If source content is too thin to support substantive claims, report material gaps rather than relying on model memory.
- Produce at least one `usable` claim before the pipeline can proceed. If abstracts/full text are insufficient, report the gap honestly; the deterministic gate will require more materials instead of allowing unsupported drafting.

## Contract preflight

- Return exactly `synthesis`, `claims`, and `research_gaps`.
- Every source ID must belong to a verified input source; every `research_gaps[].related_claim_ids` value must identify a returned claim.
- A `usable` claim needs non-empty verified support; a hypothesis without established support must use `hypothesis_only`.

Minimal shape: `{"synthesis":"...","claims":[{"claim_id":"CLM-001","text":"...","claim_type":"literature","supporting_sources":["SRC-001"],"contradicting_sources":[],"support_level":"moderate","status":"usable"}],"research_gaps":[{"gap_id":"GAP-001","description":"...","related_claim_ids":["CLM-001"]}]}`.

Return only JSON matching `references/output-schema.json`.
