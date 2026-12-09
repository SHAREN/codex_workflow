# Workflow monitor

`runtime/workflow_monitor.py` is a one-shot, local observer. It reads native
session JSONL and checkpoint state, stores byte cursors and event status in
SQLite, and prints bounded JSON containing metadata only. It does not start,
resume, message, or route work.

## Run it

Use a stable writable state path that the monitor service can access on every
run. Keep session and checkpoint roots read-only. In an isolated service
sandbox, set `--state` to a persistent file under the service's own writable
directory; do not put it in a repository, shared scratch, or per-run output
directory.

```powershell
py -3 -X utf8 -B "<project>\codex_workflow\runtime\workflow_monitor.py" scan `
  --sessions-root "<read-only native sessions root>" `
  --checkpoint-state "<read-only checkpoint state root>" `
  --state "<stable writable service path>\workflow-monitor.sqlite3"

py -3 -X utf8 -B "<project>\codex_workflow\runtime\workflow_monitor.py" list `
  --state "<same stable writable service path>\workflow-monitor.sqlite3"

py -3 -X utf8 -B "<project>\codex_workflow\runtime\workflow_monitor.py" ack <event-id> `
  --state "<same stable writable service path>\workflow-monitor.sqlite3"
```

`scan` is bounded and safe to repeat. The first run without `--cutoff-utc`
stores the current UTC cutoff and positions cursors at the ends of existing
journals. It intentionally does not backfill earlier activity. Later scans use
the persisted cutoff and per-file byte offsets, including across process
restarts. Keep using the same SQLite file; changing or deleting it creates a
new monitoring horizon.

For controlled fixture replay, pass one RFC3339 UTC value on the first scan:

```powershell
py -3 -X utf8 -B "<project>\codex_workflow\runtime\workflow_monitor.py" scan `
  --sessions-root "<fixture sessions>" --checkpoint-state "<fixture checkpoints>" `
  --state "<fixture writable path>\monitor.sqlite3" --cutoff-utc 2026-12-09T04:00:00Z
```

The cutoff is stored in the database and cannot be changed for that state
file. The command returns `baseline_initialized` when it establishes a default
first-run horizon. Scan again to see records written after that baseline.

## Events and review

The monitor accepts a deployment start only from an exact assistant
`response_item` commentary marker in a verified user-owned parent journal. It
counts unique native Luna response IDs only for a verified child thread and
turn whose `task_started` follows a parent marker. A marker after the child
turn start does not bring that turn into scope.

`deployment_start` and actionable `luna_handoff` events are offered until
acknowledged. `checkpoint_review_due` is an advisory observation for Explorer
20 and Default Executor 25 response milestones when the exact credible review
record is absent. A handoff requires an exact stalled escalation review plus
verified terminal/released evidence. Pending or stalled checkpoint state alone
is diagnostic only. Handoffs set `requires_parent_review`; nothing is launched
or escalated by the monitor. The original owner and parent remain authoritative.

Use `list` to re-read unacknowledged events and `ack` with the returned
64-character event ID after recording or dismissing the observation. Parent
resolution suppresses a pending handoff on the next scan. Acknowledgement is
only an event receipt; it is not a review, an ownership transfer, or proof of
completion.

Output includes UTC times, exact thread/worker/turn/deployment IDs, event types,
known verdicts, response/checkpoint/attempt counts, bounded file/record/byte
counts, and coded diagnostics. It excludes journal text, titles, cwd, tool
payloads, transcripts, and arbitrary evidence strings. Journal references in
diagnostics are one-way short hashes, not paths.

## Coverage and retention

The initial cutoff is the evidence horizon. Turns that started before it are
reported as outside that horizon and are not backfilled. The scanner selects
recently named date directories and journal files first, with a 4,096-file cap;
it reads at most 128 MiB total and 32 MiB per file per scan. Lines are capped
at 16 MiB, checkpoint files at 4 MiB, and response IDs at 8,192 per turn. JSON
output is capped at 500 pending events and 100 diagnostics. When enumeration,
file, byte, line, or identity checks find a gap, the result includes diagnostic
codes and marks coverage incomplete where records may have been missed. Run
another scan to continue any reported byte backlog; do not infer full coverage
from a low response count or an empty event list when `complete` is false.

Pending events and active turns are retained. Terminal turn details are
pruned after 30 days unless a pending event references them; acknowledged,
resolved, and reviewed non-deployment events after 90 days; and inactive file
cursors after 90 days. Deployment starts remain as scope anchors. Compact
deduplication tombstones are retained for 365 days. After those windows, a
recreated journal containing post-cutoff timestamps can be observed again if
its deduplication tombstone has expired.

Schedule this command only through the separately reviewed service setup. The
monitor itself has no scheduler, autostart, network, model, or thread-control
behavior. Timer frequency, elapsed time, counts, and due-review observations
are not grounds to reassign or escalate a productive owner.
