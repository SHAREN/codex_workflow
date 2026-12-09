# Project Structure

## Directory Layout

- `codex_workflow/`: route policy, role TOMLs, lifecycle CLI/runtime,
  `runtime/activity_audit.py`, `runtime/workflow_monitor.py`, and the preserved
  merge-task adapter; `activity_audit.md` documents the audit contract.
- `docs/`: runtime architecture and release notes.
- `scripts/`: release packaging and runtime, merge-task, monitor, and activity
  audit tests.
- `.github/workflows/`: pull-request verification and release automation.
- `agent_docs/`: this project's durable context and handoffs.
- `benchmarks/`, `light_benchmark/`, and root images: benchmark proposals and
  supporting illustrations.

## Modules and Responsibilities

Route Markdown and worker TOMLs define shipped workflow behavior. The Python
lifecycle runtime handles install, update, and removal; `runtime/merge_tasks.py`
preserves GitHub/Mergify merge-task tracking. `runtime/activity_audit.py`
collects bounded new activity from verified user roots, independent
agent-created roots, and verified subagents while excluding the service thread
and all descendants. Its SQLite state retains a stable report across
scan/claim/acknowledge. `runtime/workflow_monitor.py` is a separate monitor
restricted to exact Heavy deployment markers and confirmed checkpoint
evidence. `scripts/package_release.py` packages the release.

## Main Interfaces and Integration Boundaries

This is a fork of `SHAREN/codex_workflow`. The routing reference checkout,
user-installed Workflow package, and delegate MCP source are separate local
trees; they inform the work but are not modules in this repository. Resolve
them from the owner's local environment rather than relying on portable docs
for machine-specific paths. A native Luna scout is authorized to run hourly
across verified roots. The activity audit excludes its configured service
thread and lineage; isolated source tasks remain unchanged. A separate
Hydrogen Low review is invoked only for an authentic claimed audit batch.

## Tests and Supporting Assets

The focused suites are `scripts/test_workflow_runtime.py`,
`scripts/test_merge_tasks.py`, `scripts/test_workflow_monitor.py`, and
`scripts/test_activity_audit.py`. Runtime ownership and merge-task boundaries
are described in `docs/runtime_architecture.md`.
