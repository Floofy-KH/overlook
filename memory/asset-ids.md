# Asset ID conventions

Use stable, descriptive IDs that identify a conceptual asset independently of
its filename or generated revision. Prefer lowercase `snake_case` with a small
category prefix when it improves grouping, e.g. `ui_...`, `prop_...`,
`location_...`, `character_...`; do not rename an established ID casually.

Declare concrete asset needs through Cinderloom rather than assuming a tool
will discover them. Include a concise spec hint and the source usage path(s)
when known. Keep one ID for one conceptual need; use revisions/variants for
iterations rather than inventing a new identity each time. Avoid declaring
speculative needs before there is a concrete use in the project.

The precise naming grammar, asset taxonomy, and revision/variant policy have
not been explicitly approved. The examples above are practical suggestions,
not locked project policy; confirm if strict conventions are needed.
