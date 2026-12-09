# Project Core Technologies

## Languages and Runtimes

Python 3.11 or newer is required by the lifecycle CLI.

## Frameworks and Libraries

Route and operator guidance is Markdown; worker definitions are TOML. The
workflow monitor and merge-task adapter use SQLite through Python's standard
library.

## Build, Test, and Development Tools

`scripts/package_release.py` packages releases. Test suites include
`scripts/test_workflow_runtime.py`, `scripts/test_merge_tasks.py`,
`scripts/test_workflow_monitor.py`, and `scripts/test_activity_audit.py`.
GitHub Actions covers pull-request verification and release packaging.

## External Services and Infrastructure

The existing merge-task adapter uses the authenticated GitHub CLI and an
explicit SQLite database; optional Mergify queue evidence comes from a
compatible observer. Initial package `1.2.4-sharen.3` remains retained;
package `1.2.4-sharen.4` was built and verified.

## Important Technical Constraints

`runtime/activity_audit.py` is a one-shot incremental audit over verified user
and independent agent-created roots and their verified subagents. It excludes
the configured service thread and its descendants. SQLite keeps one stable
pending report until it is claimed and acknowledged; scans do not advance
while a report awaits review. The hourly caller is a native Luna scout. One
genuine timed report was reviewed by Hydrogen Low and acknowledged, though
its coverage was incomplete.

`runtime/workflow_monitor.py` remains separate: it observes exact user Heavy
deployment markers and confirmed checkpoint evidence, deduplicates events
with TTLs, and reports the evidence horizon. It does not start, resume, or
modify monitored worker threads. A prior historical scan found a real marker
but exhausted the byte budget, so its history coverage was incomplete. Guard
script compatibility is deployed, but a fresh exact worker has not produced
a native receipt confirming automatic hook operation.

The merge-task adapter does not post comments, merge, deploy, or start agent
turns. Scheduling and approved invocation belong to the host. Built-in
behavior is changed in its owning route, worker, or platform module and its
tests; installed runtime retuning is unsupported.
