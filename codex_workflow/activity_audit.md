# Local activity audit

`runtime/activity_audit.py` is a one-shot local collector. It detects new
genuine activity in verified user and independent `agent_created_thread`
sessions, including activity outside Workflow deployments. It also includes
verified subagent descendants of those roots and preserves each child's
verified role. It excludes the configured service thread and its full
descendant lineage, guardian-review threads, unsupported origins, and threads
whose parent ancestry cannot be verified. Those uncertain threads are counted
in coverage diagnostics; skipped bytes are not replayed if ancestry appears
later.
It does not schedule or call a model, send messages, or start work.

## Commands

Pass the same service-thread UUID and persistent `--state` path on every scan.
Keep the native sessions directory read-only and the SQLite file in a stable
service-owned writable directory.

```powershell
py -3 -X utf8 -B "<project>\codex_workflow\runtime\activity_audit.py" scan `
  --sessions-root "<read-only native sessions root>" `
  --state "<stable writable service path>\activity-audit.sqlite3" `
  --exclude-thread <service-thread-uuid>

py -3 -X utf8 -B "<project>\codex_workflow\runtime\activity_audit.py" begin-review <batch-id> `
  --state "<same stable writable service path>\activity-audit.sqlite3"

py -3 -X utf8 -B "<project>\codex_workflow\runtime\activity_audit.py" status `
  --state "<same stable writable service path>\activity-audit.sqlite3"

py -3 -X utf8 -B "<project>\codex_workflow\runtime\activity_audit.py" ack <batch-id> `
  --state "<same stable writable service path>\activity-audit.sqlite3"
```

The service exclusion is mandatory and bound to the state file; changing it
requires a new state path. Metadata identity is verified against the UUID in
each journal filename. Child attribution follows exact parent identity, even
when a journal is discovered before its parent; missing or unsupported parent
chains stay excluded and visible as unverified coverage.

The first scan without `--cutoff-utc` saves the current UTC cutoff and skips
all bytes already present. Later scans persist byte offsets and process only
new complete records. `--cutoff-utc` is a fixture/replay option for the first
scan; the value cannot be changed for that database.

When a scan finds activity, it stores one stable pending report. A later scan
returns that same report without advancing journal cursors, so activity
appended while review is in flight is collected after acknowledgement. Use
`begin-review` once per batch before the stronger audit. The first call claims
the batch atomically; repeats return the same report with `already_claimed`,
and `status` keeps an uncertain claim visible. Acknowledge only after the
review result is recorded by the parent. No claim or acknowledgement invokes
an external model.

## Digest rules

The report contains UTC timestamps, exact model and allowlisted role labels,
counts, bounded activity windows, token totals, terminal/tool status evidence,
diagnostics, and anonymous thread/turn labels scoped to that batch. It never
prints thread or turn UUIDs, file paths, cwd, titles, prompts, messages,
commands, tool outputs, or arbitrary evidence strings.

Token totals come only from unique `token_usage_record.payload.usage` records.
The cumulative `turn_token_usage` and `thread_token_usage` maps and
`event_msg.token_count` snapshots are ignored. Cached input is part of input;
uncached input is `input_tokens - cached_input_tokens`. Cache-write input is
shown separately and must not be added to input or total. Duplicate response
IDs and replayed activity IDs are suppressed. Retries are not inferred from
similar calls.

Elapsed spans describe observed record times unless the native record supplies
a terminal `duration_ms`; tool durations are included only when both native
start and completion millisecond values are valid. Tool failures, elapsed
time, response counts, and idle gaps do not establish a reasoning stall.

Pending and claimed reports are retained until acknowledged. Acknowledged
reports are retained for 90 days; inactive cursors, turn context, and replay
deduplication keys are retained for 365 days. Scans are bounded by the shared
monitor's 4,096 journal, 128 MiB total, 32 MiB per-file, and 16 MiB line caps,
plus a 16 MiB total metadata-read cap. Coverage diagnostics mark incomplete
scans. Reuse the same state file; after deduplication expiry, a recreated
journal with post-cutoff timestamps can be observed again.

## Independent audit checklist

For each claimed batch, the stronger read-only reviewer should:

1. Compare per-response input, cached/uncached input, output and total tokens
   with observed messages, answers, tests, and other progress. Treat cached
   input as a subset of input.
2. Compare response and activity counts by model tier, model and role; separate
   native terminal duration from observed activity spans.
3. Review exact duplicate suppression and any evidence of retries. Do not
   classify similar calls as retries without matching native evidence.
4. Separate infrastructure failures, waits and tool errors from reasoning
   evidence. Time or failed tools alone do not show a reasoning stall.
5. Check output and test claims against authorized read-only evidence. This
   digest deliberately omits output text and test command strings.
6. Verify actual escalation receipts and missed checkpoint reviews from the
   exact guard/router evidence. Counts and elapsed time are not receipts.
7. Give one prioritized next step with confidence and explicit evidence limits.

The independent audit defaults to Hydrogen Low. Use Terra only with concrete
provider or evidence reasons; reserve Sol for exceptional complexity. Review
output is advisory; the original owner and main retain authority over task
state and any next action. The parent owns that routing and any hourly
scheduler wiring.
