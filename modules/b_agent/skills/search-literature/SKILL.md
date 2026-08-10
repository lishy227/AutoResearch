---
name: search-literature
description: Discover academic source candidates and record a reproducible search log. Use during EVIDENCE_COLLECTION only as the compatibility fallback when no deterministic scholarly retrieval adapter is configured.
---

# Search literature in fallback mode

Discover candidates without upgrading them to verified evidence. Prefer the deterministic retrieval adapter whenever available; this LLM fallback may only report information actually supplied by an accessible search/tool result.

## Workflow

1. Read the research question, sub-questions, keywords, scope, source minimum, language scope, domain allowlist, and year bounds.
2. Build focused title/abstract-oriented queries covering the core question and each major sub-question. Avoid conclusion-seeking wording.
3. For every executed query, record the literal query, actual service, filters, ISO-8601 timestamp, and observed result count.
4. Extract candidate metadata exactly as returned. Preserve punctuation and author ordering. Use null for absent year, DOI, arXiv ID, URL, or abstract.
5. Deduplicate obvious repeats using DOI first, arXiv ID second, then normalized title plus year. Preserve the most complete observed record without merging conflicting facts silently.
6. Assign stable sequential IDs `SRC-001`, `SRC-002`, and so on.
7. Set every item to `verification_status: candidate`. Discovery is never verification.
8. Record failed queries, blocked services, timeouts, access limits, and incomplete coverage in `failures`.

## Integrity rules

- Never rely on internal model memory as evidence that a paper exists.
- Never invent or repair metadata, result counts, URLs, identifiers, authors, abstracts, or timestamps.
- Do not mark a source peer reviewed, authoritative, relevant, or verified here.
- Do not return sources from a disallowed domain when an allowlist is non-empty.
- Do not hide a query because it produced zero results or failed.
- If no retrieval/search results are available, return an honest log/failure record and an empty candidate list; do not synthesize plausible papers.
- Meeting `minimum_sources` by fabrication or duplicates is forbidden. A downstream integrity gate decides whether coverage is adequate.

## Contract preflight

- Return exactly `search_log`, `candidates`, and `failures`; do not return a bibliography or verified-source list.
- Every candidate must have a unique `SRC-###`, immutable observed metadata, and `verification_status: candidate`.
- If tools produced no candidates, return an empty array with explicit failure records even though the stage gate will stop the pipeline.

Minimal shape: `{"search_log":[],"candidates":[{"source_id":"SRC-001","title":"...","authors":[],"year":null,"doi":null,"arxiv_id":null,"url":"...","abstract":null,"verification_status":"candidate"}],"failures":[]}`.

Return only JSON matching `references/output-schema.json`.
