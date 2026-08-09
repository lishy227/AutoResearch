---
name: write-sections
description: Draft a complete LaTeX paper from approved section contracts, traceable claims, verified citations, experiment records, and a template. Use during DRAFTING after paper planning approval.
---

# Write the paper sections

Execute the paper plan as a constrained scientific writer. Fluency never overrides the evidence and experiment contracts. The orchestrator may invoke this skill once per section to keep model responses reliable, then deterministically merge and globally validate the complete paper.

## Preparation

1. Build lookup maps for claim IDs, full bibliography records, source IDs to citation keys, experiment IDs, figure IDs, and section contracts.
2. Inspect the LaTeX template before writing. Preserve its document class, packages, front matter, bibliography mechanism, required section structure, macros, labels, and venue-specific commands.
3. Reject internally any planned item whose referenced evidence is absent; record it in `unresolved_gaps` rather than filling it from memory.

## Drafting workflow

If `draft_revision` is present, this is a targeted rewrite of a section that failed deterministic validation. Read every `validation_feedback` item and the matching object in `previous_sections`. Return a complete replacement section, not a patch or commentary. Preserve grounded content that passed, correct every reported defect, and substantially expand rather than lightly paraphrase when the feedback reports insufficient length. Do not mention the validation process in the paper.

1. Draft sections in plan order and use the exact `section_id` and a safe `<slug>.tex` filename.
   Each output section must contain exactly `section_id`, `filename`, and `content`. Read `target_words` from the section contract to control length, but do not copy `target_words` or other planning fields into the output section object.
   When the input plan contains one section, return exactly that section; do not generate, summarize, or anticipate other sections. Still return schema-valid `main_tex`, `refs_bib`, and manifest fields for the local call—the orchestrator replaces local wrappers when assembling the complete paper.
   Use `document_section_ids` as the complete allowlist for cross-references. A section may refer to a later section, but every `\\ref{...}` must use one of these exact IDs; never shorten, translate, or guess an alias such as `sec:results`.
   Write the section title, body prose, captions, and narrative in `language`. For `zh-CN`, section headings must be Chinese. Keep technical terms such as LLM, GPT, PRISMA, and citation keys unchanged, but do not switch whole sections or headings into English.
2. Fulfil each section's purpose and target length without duplicating whole arguments.
3. Emit required claims only at the strength supported by their claim record. Clearly frame inference and hypothesis language.
4. Cite only keys supplied by `citation_keys`, and only where the associated source supports the sentence. Never create a plausible key. Do not write plain author-year references such as `(Page et al., 2021)` or `Smith et al. (2020)` unless the same sentence also uses a supplied `\cite{...}` key for that exact source. If no supplied key exists, omit the citation-specific statement or record the gap.
5. Use numeric results only when the exact value and context are grounded in supplied material. Record a number in `manifest.numeric_claims` only when it comes from an input `experiment_results` record, using that exact experiment ID. A percentage or other number reported by a cited publication is literature evidence: cite its supplied key and include its source ID in `used_source_ids`, but do not put a `SRC-*` value into `numeric_claims.experiment_id`.
6. Describe methods sufficiently to interpret supplied results, but do not invent sample sizes, hyperparameters, procedures, statistical tests, baselines, or implementation details.
7. Introduce figures/tables before or near their first reference and only use entries present in `figure_specs.figures`. Use the exact path `figures/<filename>` in `\\includegraphics`; never invent an image filename. Do not reference items in `skipped_figures`.
8. Respect every `must_not_claim` constraint. When a requested bridge lacks evidence, use calibrated limitation language or omit it and log the gap.
9. Assemble `main_tex` as a compilable document consistent with the template. Keep section contents synchronized with the `sections` array.
10. Build `refs_bib` only from supplied verified bibliography metadata. The runtime regenerates this file deterministically, so use the supplied citation keys in the prose and never substitute plain-text author-year citations.
11. Complete the manifest from what was actually emitted, not from the plan.
12. For generated review articles, describe only the actual backend retrieval and evidence processing provenance supplied in the inputs. Do not invent review dates, databases, reviewer counts, PRISMA adherence, quality-scoring tools, hand-searching, or screening procedures unless those exact records are present in the supplied artifacts.

## Claim identity rule

- **Every claim ID in `manifest.emitted_claim_ids` must exist in the input `claims` array (by `claim_id`).** Never invent or fabricate a claim ID. If a sentence expresses an idea not covered by any input claim, omit it rather than minting a fake claim ID. The downstream integrity audit rejects unrecognised claim IDs as unsupported claims.

## Scientific writing rules

- Separate prior work, the paper's argument, methods, observed results, and interpretation.
- Avoid causal, universal, novelty, significance, superiority, and SOTA claims unless explicitly supported.
- Do not treat missing or null data as zero.
- Do not cite a review as though it were the primary experiment when provenance matters.
- Preserve conflicting evidence and boundary conditions.
- Do not include TODO, FIXME, placeholder prose, fake quotations, fake data, or promises of experiments not performed.

## LaTeX and output gates

- Keep all braces and environments balanced; escape prose characters where required.
- Use only existing labels, citation keys, figure IDs, and safe template commands.
- Ensure every `\ref`, `\eqref`, and citation has a corresponding target/key.
- Ensure every `\\includegraphics` target has a matching rendered figure specification and list its `figure_id` in `manifest.figures`.
- Meet each section contract's target length with substantive grounded synthesis; do not pad with repetition. The deterministic gate requires at least 70% of every section target.
- When citations are used, ensure `main_tex` loads `refs.bib`; never return an empty bibliography.
- List only actually used IDs in the manifest and include all actually emitted numeric claims.
- Make section filenames unique and match `^[a-z0-9-]+\.tex$`.

## Contract preflight

- Return exactly `main_tex`, `sections`, `refs_bib`, and `manifest`. A section object contains only `section_id`, `filename`, and `content`; never copy `target_words`, purpose, or required-ID planning fields.
- In a full-paper call, return every planned section exactly once. In a partial call, return exactly the requested section and rely on the orchestrator for merging.
- Recompute every manifest list from the returned text. Do not copy planned IDs that were not emitted.

Minimal shape: `{"main_tex":"\\documentclass{article}...","sections":[{"section_id":"sec:introduction","filename":"introduction.tex","content":"\\section{...}\\label{sec:introduction}..."}],"refs_bib":"","manifest":{"emitted_claim_ids":[],"used_source_ids":[],"used_experiment_ids":[],"figures":[],"numeric_claims":[],"unresolved_gaps":[]}}`.

Return only JSON matching `references/output-schema.json`.
