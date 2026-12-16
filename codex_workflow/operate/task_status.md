# Task status snapshot

Run the read-only status command from a workflow package:

```text
python -B WORKFLOW_RUNTIME/workflow.py task-status --project PATH --evidence-dir PATH --merge-db PATH --queue-db PATH --task TASK_ID --cleanup-check-id CHECK_ID --cleanup-for TEST_ID
```

`--project` defaults to the current directory. `--evidence-dir`, `--merge-db`,
`--queue-db`, `--task`, `--cleanup-check-id` and `--cleanup-for` are optional; without a source
the corresponding section reports `unknown`. The default check evidence
directory is `.task/check-evidence` under the Git worktree.

The command reads Git state, the local GitNexus index when its CLI is available,
check records, and existing PR and Mergify SQLite snapshots. It does not call
GitHub, run checks, start observers, or change a queue. PR and Mergify results
are cached observations; their timestamps and checked revisions are shown. The
PR adapter stores an aggregate status and required check names, not every
individual GitHub check-run result.
Check records are compared with the current checkout revision. A different
revision is stale; a matching revision does not by itself prove merge readiness.

`--cleanup-check-id` selects the latest #9 check record whose `check` value
exactly matches that ID. The report includes its status, freshness, record path,
and finish time. It does not infer a cleanup check from similar names. Without
an exact ID or matching record, cleanup is `unknown`; blocked records remain
blocked, and only a passing current record is marked current.
Add `--cleanup-for TEST_ID` to require the exact test binding, including
when reviewing older unbound records. Bound cleanup becomes stale after
a new test attempt, not after test reuse. A launcher failure is reported
as `start_failed`, not as the previous pass. The cleanup section reports
cleanup only; gate both IDs separately for acceptance.

The report keeps other available sections when an individual source is missing
or unreadable. It is a status summary, not a merge approval.
