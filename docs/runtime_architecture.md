# Lifecycle Runtime Architecture

The lifecycle runtime separates fixed release definitions, installation state,
generated outputs, and project-owned content.

## Data ownership

- Route documents and worker TOMLs: authoritative behavior distributed by a
  release.
- `agent_lifecycle.md`: shared main-agent capacity, queue, worker reuse/release,
  and role-transition rules for routes, installation, and closure.
- `~/.codex/codex_workflow/operate/`: user command guides, the user-level
  instruction source, and package version metadata.
- `~/.codex/codex_workflow/install_state.json`: installed version and ownership
  manifests.
- Heavy and Archivist contracts: fixed release inputs copied unchanged.
- Worker TOMLs and workflow-owned Codex settings: materialized outputs.
- `[agents]` concurrency settings: user-owned platform controls, preserved by
  bootstrap, update, and removal; session capacity can impose a lower limit.
- User-level `AGENTS.md`: one marked workflow region containing route,
  documentation, rollout, and lifecycle-command policy.
- Project `AGENTS.md`: native project-owned personalization, never generated or
  wrapped by the current workflow.
- Project documentation updates during deployment: main owns `project_progress.md`,
  `project_diary.md`, and `latest_session_work.md`; Archivist owns other
  assigned public and project documents plus the closing read-only Git handoff
  and deployment token report. An installer-assigned Archivist may initialize
  new or still-template versions of the three state documents.

## Module boundaries

- `layout.py`: package and target path contracts.
- `platform_settings.py`: fixed workflow-owned Codex TOML keys.
- `markers.py`: user-region handling and legacy project-wrapper parsing.
- `project_ops.py`: project state, documents, ignore rules, and legacy-wrapper
  migration.
- `runtime_ops.py`: user-level runtime and generated outputs.
- `backup.py`: persistent update backups.
- `transaction.py`: atomic file writes and compensating rollback.
- `plan.py`: validated mutation plans and compact summaries.
- `lifecycle.py`: composition only; it owns no low-level transformation.
- `release.py`: release selection, checksum, and safe extraction.
- `runtime/workflow.py`: CLI parsing, direct application, two-phase removal, and
  incoming-runtime delegation.

The removal plan preserves native project `AGENTS.md`, deletes private workflow
state, strips only the marked workflow region from the user-level `AGENTS.md`,
removes workflow-owned Codex settings and worker files, and cleans the dedicated
runtime directory. A legacy wrapped project entry is first restored to ordinary
project instructions. `agent_docs/` and unrelated user-level content remain.

## External merge task runtime

`runtime/merge_tasks.py` is an opt-in deterministic adapter; it uses the
authenticated GitHub CLI and an explicit SQLite database outside the project.
The CLI never posts comments, merges, deploys or starts Codex threads.

Example (replace placeholders with the owning task's actual values):

```bash
python3 codex_workflow/runtime/workflow.py merge-task --db /path/to/tasks.sqlite bind --task TASK --repo OWNER/REPO --pr NUMBER --head SHA --goal merged
python3 codex_workflow/runtime/workflow.py merge-task --db /path/to/tasks.sqlite poll --task TASK
python3 codex_workflow/runtime/workflow.py merge-task --db /path/to/tasks.sqlite pending --task TASK
python3 codex_workflow/runtime/workflow.py merge-task --db /path/to/tasks.sqlite ack --task TASK --event EVENT_ID
```

The optional `poll --queue-db PATH` consumes the current-head snapshot from
a compatible Mergify observer, not arbitrary comment prose. The runtime
checks GitHub's exact PR identity, SHA and trusted check-app identities.
Rebinding a changed head requires the explicit `bind --replace-head` option.
Routine waiting emits no actionable event; transitions are durable and
unacknowledged events can be read after restart. An old poll cannot overwrite
a newer recorded observation. A GitHub-attested Mergify merge completes a
merge goal; deployment and verification goals remain at
`RELEASE_REVIEW_REQUIRED` until the owning project's independent acceptance.
The host owns scheduling and any approved agent invocation. This runtime
does not install a daemon or start agent turns implicitly.

## Upgrade contract

1. The installed launcher selects and safely acquires the incoming release.
2. The incoming CLI validates and applies the update using the target
   version's runtime; the installed launcher does not apply its own
   version-specific package schema to that incoming release.
3. The incoming release replaces installed routes and worker definitions.
   Worker surfaces are copied from the incoming role files.
4. Native project instructions are not part of the update surface. A legacy
   workflow-owned project wrapper is validated against its recorded source,
   then its personalization and local regions become ordinary `AGENTS.md`
   content.
5. Legacy marker drift or ambiguous legacy content stops before live writes.
6. Every write command validates and applies one mutation plan with rollback.

Changing built-in behavior requires updating its owning route, worker, or
platform module and the corresponding tests; installed retuning is unsupported.
