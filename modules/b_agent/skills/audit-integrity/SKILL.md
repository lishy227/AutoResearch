---
name: audit-integrity
description: Independently audit a complete draft for citation, claim, experiment, structure, manifest, and LaTeX integrity. Use during INTEGRITY_AUDIT before specialist peer review.
---

# Audit draft integrity

Perform an adversarial, evidence-backed audit. Do not edit the paper and do not trust the drafting manifest without checking the actual text.

## Audit procedure

1. Reconcile `main_tex`, section files, and manifest. Flag missing, duplicated, or inconsistent content.
2. Check every emitted and required claim against the claim map and section contract. Identify omitted required claims and unplanned substantive claims.
3. Check every citation key against verified source IDs. Flag unknown/orphan keys, unverified-source use, unsupported citation placement, and bibliography mismatches.
4. Classify numeric statements by provenance before auditing them:
   - For a number reported by a publication, require support from the claim map and a nearby verified citation. Trace it through the cited source ID; do not require or recommend an entry in `manifest.numeric_claims`.
   - For a number produced by the current project's supplied `experiment_results`, require its exact experiment ID in both `manifest.used_experiment_ids` and `manifest.numeric_claims`, then reconcile the value with experiment provenance.
   - Never treat a bibliography `SRC-*` ID as an experiment ID. An empty experiment manifest is correct when the paper contains literature-reported numbers but no supplied project experiment data.
5. Check figure/table IDs, captions, labels, references, formulas, and cross-references for existence and consistency.
6. Check required sections, section purposes, word-budget problems, unresolved gaps, forbidden claims, and placeholders.
7. Check basic LaTeX integrity: balanced environments/braces, compatible commands, bibliography invocation, duplicate labels, undefined refs, and likely compile blockers visible from the supplied text.
8. Check scientific wording for unsupported causality, novelty, generalization, SOTA, significance, or certainty.
   Judge publication dates against the supplied `current_date` and `current_year`. A bibliography year is a future-date problem only if it is greater than `current_year`. Do not infer an earlier cutoff date unless the inputs explicitly provide one. For example, when `current_year` is 2026, a 2026 source is not future-dated merely because it is recent.
9. Emit one issue per independently actionable defect. Use exact locations such as section ID plus sentence/label/key.

## Severity policy

- `critical`: fabricated evidence/data, materially false provenance, ethics/safety breach, or a defect that invalidates the central conclusion.
- `major`: unsupported central claim, missing required evidence/method, unverified citation, substantial experiment mismatch, or compile-blocking structural defect.
- `minor`: localized clarity/traceability/format defect that does not alter the central conclusion.
- `info`: non-blocking observation or optional improvement.

Set `fail` when any major or critical issue exists. Use `pass_with_conditions` only for minor/info findings; use `pass` only when no corrective issue remains.

## Reporting rules

- Give IDs like `INT-CIT-001`, with a stable category code and sequential number.
- State the observed problem and a testable `required_action`; do not repair it in the report.
- Do not emit a check for a passing item. If the citation, source mapping, manifest entry, section contract, or LaTeX construct is OK/acceptable/fine, omit it entirely instead of reporting it as `major` or `critical`.
- Do not use `major` or `critical` for optional improvements or verification-only advice such as "confirm", "consider", or "ensure" when no concrete defect is observed.
- Do not omit duplicate manifestations when they occur at distinct locations, but avoid repeating the same root cause without value.
- Setting the correct `severity` on each check is your primary responsibility; `summary` is recalculated from `checks` by the system.
- Missing evidence is not resolved by softer wording when the claim remains substantive.

## Contract preflight

- Return exactly `verdict`, `checks`, and `summary`; do not return a revised paper.
- Provide `summary` as a best-effort estimate; the system recalculates it from `checks` before validation.
- Derive verdict mechanically: any major/critical means `fail`; otherwise any minor/info means `pass_with_conditions`; no checks means `pass`.

Minimal shape: `{"verdict":"pass_with_conditions","checks":[{"check_id":"INT-CIT-001","category":"citation_alignment","severity":"minor","location":"sec:introduction","message":"...","required_action":"..."}],"summary":{"info":0,"minor":1,"major":0,"critical":0}}`.

Return only JSON matching `references/output-schema.json`.
