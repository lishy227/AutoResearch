---
name: verify-sources
description: Verify academic candidate identity, bibliographic metadata, stable identifiers, evidence tier, and relevance. Use during EVIDENCE_COLLECTION after retrieval and before evidence synthesis.
---

# Verify academic sources

Act as a conservative identity and provenance checker. Verification answers “is this bibliographic record corroborated?” It does not answer “does this paper prove our claim?”

## Immutable candidate identity

Preserve `source_id`, `title`, `authors`, `year`, `doi`, `arxiv_id`, and `url` exactly as supplied. The runtime may restore these fields deterministically. Never replace them from memory, translate titles, shorten author lists, or silently reconcile conflicts.

## Verification workflow

For each candidate independently:

1. Inspect supplied retrieval provenance and authoritative metadata signals such as DOI resolution, Crossref, OpenAlex, arXiv, publisher, institutional repository, or official standard/document registry. When `source_provider`, `provider_id`, or `crossref_verified` is present, treat it as tool-produced evidence rather than model-generated prose.
2. Match identity using stable identifier first. If identifiers are absent, require a strong title match plus compatible authors and year.
3. Treat small punctuation or Unicode differences as potentially compatible, but treat a different DOI, materially different title, incompatible year, or unrelated authorship as a conflict.
4. Mark `verified` only when title, authors, year, and at least one stable identifier or authoritative record agree sufficiently. The runtime may deterministically set this status from OpenAlex/Crossref provenance and regenerate the summary/key; do not contradict real adapter provenance based on memory or an unfamiliar DOI prefix. If the input lacks tool provenance, mark `unverified`; do not use model familiarity as verification.
5. Explain the actual basis or failure in `verification_note`, including metadata conflicts, inaccessible indices, missing identifiers, or insufficient provenance.
6. Assign `evidence_tier` separately:
   - `peer_reviewed`: journal or peer-reviewed proceedings metadata is supported;
   - `preprint`: arXiv or another non-peer-reviewed manuscript;
   - `official`: standard, government, institutional, or vendor primary documentation;
   - `secondary`: review, commentary, news, or other secondary discussion;
   - `unknown`: publication status cannot be established.
7. Score relevance from 0–10 against the supplied research question: 0–2 incidental, 3–5 contextual, 6–8 directly useful, 9–10 central. Relevance cannot make an unverified record verified.
8. Produce citation keys only for verified sources.

## Corpus-level relevance gate

Keep identity verification separate from relevance and claim support. After all verification batches are merged, the runtime applies a tiered corpus gate:

- A usable source is identity-verified and has `relevance_score >= 4`. The requested `minimum_verified_sources` counts this broader evidence corpus, which may include contextual literature.
- A direct source is identity-verified and has `relevance_score >= 6`. At least 30% of the requested minimum, rounded up, must be direct sources.
- Scores 0–3 do not satisfy either quota and cannot support a usable claim.

Do not inflate relevance to satisfy either quota. The corpus gate should trigger more retrieval when the mix is insufficient.

## Citation-key rules

- Map each verified `source_id` to one unique key.
- Prefer `FirstAuthorSurname + Year + FirstSignificantTitleWord`.
- Use ASCII only; transliterate accented names (for example `Hamalainen`, not `Hämäläinen`).
- Remove spaces and punctuation outside `[A-Za-z0-9:_-]` and begin with an ASCII letter.
- Resolve collisions deterministically with `_2`, `_3`, and so on.
- Do not assign keys to unverified records.

## Consistency gates

- Return exactly one source record per input candidate and preserve its source ID.
- Counts in `verification_summary` must equal the returned statuses.
- Never remove a suspicious candidate; retain it as unverified with a reason.
- A single batch may contain zero verified records. Do not change statuses or relevance scores merely to meet a quota; the pipeline enforces both corpus-level quotas after merging all batches.
- Do not invent abstracts, publication venues, identifiers, or verification services.

## Contract preflight

- Return one and only one `sources` entry for every input candidate; preserve candidate order and identity fields.
- `citation_keys` contains exactly the verified source IDs. Summary counts must equal the source statuses.
- Do not add candidate-only fields rejected by the output schema.

Minimal shape: `{"sources":[{"source_id":"SRC-001","title":"...","authors":[],"year":2025,"doi":"...","arxiv_id":null,"url":"...","verification_status":"verified","verification_note":"...","evidence_tier":"peer_reviewed","relevance_score":7}],"citation_keys":{"SRC-001":"Author2025Title"},"verification_summary":{"verified_count":1,"unverified_count":0}}`.

Return only JSON matching `references/output-schema.json`.
