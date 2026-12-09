# Native model family selection

The actual model selected for the current director turn determines the target
generation. Do not read the global default or change configuration. Keep each
Workflow role in its assigned model tier: Luna for routine roles, Terra for
medium/high fallback, and Sol for Senior.

| Director generation | Routine roles | Terra | Senior Sol |
| --- | --- | --- | --- |
| GPT 6.2 | GPT 6.0 Luna | GPT 6.1 Terra High | GPT 6.2 Sol High |
| GPT 6.1 | GPT 6.0 Luna | GPT 6.1 Terra High | GPT 6.1 Sol High |
| GPT 6.0 | GPT 6.0 Luna | GPT 6.1 Terra High | GPT 6.0 Sol High |

Select the exact generation first. If the target generation is unavailable in
the required tier, select the nearest verified generation in that tier and
prefer the older generation on a tie. Never substitute Sol for Terra or Luna.
Unknown model identities, missing catalog entries, missing profiles, or effort
mismatches fail closed for review.

Use actual journal evidence when available. Explicit actual model evidence is a
fallback when the exact current turn cannot be verified; global configuration
is never model evidence. The routing helper returns the canonical role, selected
model ID, effort, and exact profile name to pass as `agent_type`.

`senior_executor_gpt60` and `senior_executor_gpt61` are generation-matched
aliases of `senior_executor`. They have the same ownership, budget, sandbox,
acceptance duties, and closure identity. They are not additional worker
capacity. Verify the selected profile's model and effort before dispatch, then
verify the actual worker model after it starts. Do not reuse a worker whose
model does not match the selected profile.

The routing helper is a deterministic Workflow-level gate. It does not prove
that every direct native spawn call is intercepted by the platform. A local
profile catalog or session may be stale; report a mismatch and use the normal
authorized refresh process rather than silently choosing another role.
