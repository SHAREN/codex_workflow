# Latest Session Work

## Direct native routing — 2026-12-10

Source branch: `fix/native-codex-routing-20261210`, based on `1e4f087`.
The user-owned `~/.codex/codex_workflow/settings.json` currently contains
`hydrogen_enabled: false`. Read or change it with
`python runtime/orchestration.py --hydrogen status|disabled|enabled`.
Hydrogen's Codex MCP server is also disabled by the owner; re-enabling both
requires a new owner request. Native dispatch preserves the selected director,
Luna checkpoints, Terra/Senior budgets and independent verification.

The installed router and the one-line runtime update exclusion were promoted
selectively. Existing installed Terra instructions were retained and augmented
to accept `disabled_by_user`; its local template was synchronized to that
profile. The installed check selected `gpt-6.1-terra` via built-in OpenAI.
The source acceptance gate passed 29 focused tests, GitNexus and Git checks.
No Codex thread or model inference was launched for validation.

The prior supervision work below is retained as context.


The integration branch is `feat/forkflow-supervision-20261209`, based on
`9bd5c1b`. It packages the model router, worker profiles, checkpoint guard,
and one-shot event reader while preserving the Mergify adapter.

The dedicated Codex heartbeat is active on Home PC. Its activity reader starts
from a fresh cutoff, records new ordinary Codex activity, and excludes the
service and its descendants. A durable pending and claimed batch supports
one independent reviewer per changed scan. The original task owner retains
authority over its working thread.

The expanded audit was verified through an actual timer-driven turn, not just
a manual probe. The claimed batch reached Hydrogen Low and was acknowledged.
The output recorded incomplete coverage. The one-time verification window
was replaced by the steady hourly schedule.

The event reader passed 13 focused tests and independently matched a real
user deployment marker. The historical replay hit the byte cap and reported
incomplete coverage. Two native service scans verified local runtime and
database access. The native service also ran a Luna child and successfully
called Hydrogen High after reading the synthetic stall test. The validated
success receipt blocked Terra fallback. Synthetic fixtures tested Terra and
Sol admission separately.

The activity audit suite adds 12 tests and a seven-question reviewer checklist.
The isolated first-stage release is retained in the Home PC release catalog.
The expanded audit is packaged in `1.2.4-sharen.4`. See `project_progress.md`
for the outstanding release and guard gates.
