---
name: deployment-token-report
description: Compile per-agent rollout counts and cached-input, input, and output token totals from Codex local session JSONL after a substantive workflow deployment. Use only for the workflow's required post-deployment usage handoff, not for direct-fast-path work or live cost estimation.
---

# Deployment Token Report

<!-- codex-workflow-skill: deployment-token-report -->

Use this skill only as Archivist for an assigned deployment closure, after all
assigned documentation updates, compact checks, and Git inspection are complete.
Treat that closure state as sealed;
the repository and closure evidence remain unchanged after reporting starts.

Use the supplied deployment ID unchanged. It must match
`[a-z0-9][a-z0-9_-]{0,63}` and the main agent's deployment marker:

```text
<!-- codex-workflow-deployment-start: <deployment_id> -->
```

Run the bundled `scripts/report_tokens.py` with `--deployment-id`,
`--format markdown`, and `--profile-output <absolute-path-outside-repo>`.
Choose a new local JSON file path. The script refuses to overwrite an existing
file. Let it use `CODEX_THREAD_ID` to identify this Archivist
rollout, resolve its parent main-agent thread, find the exact marker in
assistant message text there, and read only metadata and token-count fields
beneath `~/.codex/sessions/`. Accept the marker when surrounded by Markdown or
explanatory prose. Exclude guardian sessions.

Return only the script's six-column Markdown table verbatim to the main agent,
with no pricing, estimates, inferred usage, or additional statistics. Treat a
script failure or incomplete-evidence warning as the report result and return
the limitation verbatim.

The required table template is exactly:

```text
| Agent | Quantity | Rollouts | Cached input | Input | Output |
| --- | ---: | ---: | ---: | ---: | ---: |
| <agent role> | <count> | <count> | <tokens> | <tokens> | <tokens> |
```

Keep the columns exactly as shown and preserve every data row emitted by the
script, including its final `main agent` row.

The table and the profile's `own_*` fields use the same attributed
`last_token_usage` records. `Input` includes the cached-input subset.
`Rollouts` counts those records after confirmed replays are removed.
The profile keeps raw and inherited usage separately. Ambiguous matches
remain in own usage with a warning; do not subtract them manually.
Stop totals when the script starts, excluding Archivist's post-tool final
response and the main agent's later final response.

The same invocation writes a local aggregate JSON profile with token, tool,
wait, compaction, and replay metadata. Inspect its warnings and pass the
profile path and any limitations to the main agent with the unchanged table.
The deployment window begins at the exact assistant marker. The profile joins
split journals only when their identity and abort/resume sequence agree.
Worker fork counts describe requests by mode. Command duration sums can
overlap, while the union counts overlapping time once. Missing duration
evidence remains unavailable. Only events in the report window are counted.
All totals are local journal metadata, not billing or quota consumption. `--profile` remains
available for a standalone diagnostic profile.
