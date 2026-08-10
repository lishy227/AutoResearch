---
name: plan-literature-search
description: Create reproducible academic database queries from an approved research brief. Use during EVIDENCE_COLLECTION before deterministic OpenAlex, Crossref, or other retrieval adapters execute searches.
---

# Plan the literature search

Design complementary discovery queries. This skill plans retrieval; it does not retrieve, verify, rank, or fabricate publications.

## Inputs and boundaries

- Use the primary question, sub-questions, keywords, scope, methodology, and constraints in `research_brief`.
- Treat `minimum_sources` as a coverage target for the downstream adapter, not a result count to promise.
- Respect `allowed_domains`, `language_scope`, `year_from`, and `year_to` without inventing additional restrictions.
- Queries should normally be in English because the configured scholarly indices normalize English metadata. Include translated domain terms when multilingual coverage is required.

## Query design workflow

1. Decompose the question into concept blocks: phenomenon/intervention, population/context, outcome, method, and comparison when applicable.
2. Identify spelling variants, abbreviations, broader terms, and narrower terms. Prefer terms likely to occur in titles and abstracts.
3. Create three to eight queries with distinct purposes:
   - a high-recall core query;
   - focused queries for major sub-questions;
   - method or measurement queries when design evidence matters;
   - contradiction, limitation, replication, or review queries when relevant;
   - seminal and recent-work coverage when a time dimension matters.
4. Keep each query concise. Use boolean operators and quoted phrases only when they improve bibliographic retrieval; avoid search-engine instructions and full-sentence prompts.
5. In `purpose`, explain the evidence role of the query. In `covers`, use the actual primary/sub-question text or stable short identifiers present in the brief.
6. Carry user-supplied year bounds through unchanged. Recommend a new bound only when logically required, such as a technology introduced after a known period; otherwise use null.
7. Review the set for redundancy and missing concept blocks.

## Prohibitions and gates

- Do not output titles, authors, DOI/arXiv identifiers, URLs, citations, or estimated result counts.
- Do not claim that a database contains enough sources.
- Do not encode conclusions such as “proves effectiveness” into queries.
- Do not make every query a minor synonym variant; each must add coverage.
- Ensure `year_from <= year_to` whenever both are present.
- Produce at least three valid queries even for a narrow topic, using complementary evidence purposes rather than padding.

## Contract preflight

- Return only `queries`, `year_from`, and `year_to`. Each query item contains exactly `query`, `purpose`, and `covers`.
- Use JSON null for an unspecified year; never use an empty string or prose such as "all years".
- Count 3--8 unique queries and confirm every `covers` entry refers to the supplied brief.

Minimal shape: `{"queries":[{"query":"...","purpose":"...","covers":["..."]},{"query":"...","purpose":"...","covers":["..."]},{"query":"...","purpose":"...","covers":["..."]}],"year_from":null,"year_to":null}`.

Return only JSON matching `references/output-schema.json`.
