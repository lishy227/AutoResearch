---
name: render-figures
description: Convert an approved evidence-backed figure plan into safe declarative publication-figure specifications. Use after paper planning whenever planned figures must be rendered into local assets for drafting, revision, LaTeX compilation, or handoff.
---

# Specify publication figures

Translate each approved `figure_plan` item into one deterministic plot specification. The host renders the specification with a fixed matplotlib tool; never return Python, shell commands, base64 data, or claims that a file already exists.

## Workflow

1. Process every planned figure exactly once and preserve its `figure_id`.
2. Use only values present in supplied claims or experiment records. Never estimate a missing value from prose or a visual.
3. Preserve `data_source_ids` from the approved plan and include every source used by the plotted values.
4. Select the simplest supported type: `bar`, `grouped_bar`, `line`, `scatter`, or `heatmap`.
5. Use `<figure_id>.png` as the filename and a supported aspect ratio.
6. Make every series length agree with its labels or x-values.
7. Write a factual caption that states what is shown and important comparison limitations. Do not add a `Figure N:` prefix.
8. If the approved sources do not contain extractable numeric data, omit that figure by returning it in `skipped_figures` with a concrete reason. Do not fabricate a visual.

## Safety and integrity

- Return declarative JSON only. The host owns execution and filesystem access.
- Do not introduce unapproved figure IDs or data sources.
- Do not use pie charts, 3D charts, decorative imagery, deceptive axes, or unsupported transforms.
- Do not claim statistical significance unless the supplied record contains the test and result.
- Keep titles and labels concise enough for print at 300 DPI.

Return only JSON matching `references/output-schema.json`.
