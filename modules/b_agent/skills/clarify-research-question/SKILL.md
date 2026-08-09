---
name: clarify-research-question
description: Convert an approved topic or preliminary question into an answerable, scoped research brief for conceptual, review, or empirical papers. Use during RESEARCH_FRAMING before literature collection and research-design approval.
---

# Clarify the research question

Transform the user's request into a research contract. Preserve intent; narrow ambiguity without quietly changing the topic, population, setting, period, paper type, or requested language.

## Interpret the inputs

- Treat `topic` as the binding subject.
- Use `preliminary_question` as a draft, not as verified fact.
- Obey `constraints` and `research_domain` when defining scope and terminology.
- Match `methodology.type` to `paper_type` exactly.
- Write all natural-language fields in the requested `language`; retain established technical names when translation would reduce precision.

## Workflow

1. Extract the target phenomenon, population or corpus, context, comparison, outcome, and time boundary when present.
2. Identify ambiguity that can be resolved conservatively from the request. Do not invent a dataset, institution, intervention, sample, result, or venue requirement.
3. Form one primary question that is specific, answerable by the selected paper type, and neutral about the result.
4. Add a small set of non-overlapping sub-questions. Each must supply evidence needed to answer the primary question.
5. Add hypotheses only when they are meaningful and testable. For a descriptive review or conceptual paper, return an empty list rather than artificial hypotheses.
6. Separate `in_scope` from `out_of_scope`. Explicitly exclude attractive but unsupported extensions.
7. Select a design consistent with the paper type:
   - conceptual: construct definition, comparison, framework, argument, or theory integration;
   - review: systematic, scoping, narrative, bibliometric, or another justified review design;
   - empirical: observational, experimental, quasi-experimental, survey, case study, simulation, or another design supported by available materials.
8. List concrete `data_requirements`. Describe what would be required; never imply it is already available.
9. Generate searchable keywords spanning the core concept, method, population/context, and close synonyms.
10. Flag privacy, consent, vulnerable populations, dual use, bias, conflicts, sensitive data, or other ethics issues. Use an empty list only when none is apparent.

## Quality gates

- The primary question must be one question, not a bundle of unrelated aims.
- The question must not presuppose superiority, causality, significance, or a desired conclusion.
- Scope, design, data requirements, sub-questions, and hypotheses must agree.
- Causal wording is allowed only when the proposed design could identify causality.
- Do not add facts, citations, numeric targets, or claimed findings.

## Contract preflight

- Return exactly the schema field names; do not substitute `primary_question`, `research_questions`, `in_scope`, `out_scope`, `ethical_risks`, or top-level `data_requirements`.
- Put scope values inside `scope`, and design/data requirements inside `methodology`.
- Before returning, verify all required fields are present and `methodology.type` exactly equals the input `paper_type`.

Minimal shape: `{"research_question":"...","sub_questions":[],"hypotheses":[],"scope":{"in_scope":[],"out_of_scope":[]},"methodology":{"type":"review","design":"...","data_requirements":[]},"keywords":["...","...","..."],"ethical_flags":[]}`.

Return only one JSON object matching `references/output-schema.json`; do not add commentary or alternate field names.
