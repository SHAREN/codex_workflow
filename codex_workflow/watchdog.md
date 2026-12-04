# Quiet orchestration and worker observation

The native parent-child lifecycle is authoritative. Use this guide for Heavy
deployments; the optional observer is a diagnostic aid, not a second scheduler.
No worker slots are reserved for a resident watcher. No agent, server, hook,
scheduled task, or model request is started by installation.

## Dispatch and wait

Give each ready package one complete capsule and Task ID, with exclusive
ownership, acceptance gates, and verified startup evidence. Keep independent
production packages parallel. Admit Tester when there is a concrete artifact or
a useful independent verification-design package, not just to occupy capacity.
Keep routine troubleshooting with its owner; no status-only messages or
repeated nudges. Send a concise delta only for a material new decision.
Workers return a terminal evidence-linked report, or a genuine blocker.
Collect the required reports across waves, then synthesize once.

Use native wait_agent with timeout_ms=1200000, within the actual supported
bounds. A genuine completion can return early; an intermediate message is not
proof of completion. Drain actionable results and wait only for outstanding,
active, started assignments. Never use repeated sleep, shell sleep, generic
cell waits or list/status loops to wait for agents. For an external readiness
condition, prefer a bounded event/command wait owned by the responsible worker;
do not wake Sol every minute. Do not replace native result delivery with a shell.

## Required timeout recovery (read-only)

On the first and each later empty native timeout, run ONE reconciliation:

1. Query the native worker states once (list_agents or the host equivalent).
   Collect terminal reports, release/reuse as permitted, remove terminal or
   unstarted IDs from the wait set, and dispatch any newly ready packages.
2. For outstanding active or uncertain workers, run a single batched snapshot
   using runtime/watchdog.py wait with --timeout 0, explicit worker IDs and
   turn IDs when available, and a UTC time before their dispatch. Read only
   the compact JSON. This is required when the local logs and Python are
   accessible; otherwise record the unavailable capability and use native
   states plus one targeted diagnostic. Never retry a failed observer unchanged.
3. Store the returned progress_checkpoint in the existing Task ID queue.
   Pass it back as --previous-checkpoint '<compact JSON>' on the next empty
   timeout for the same assignments. The observer counts unchanged intervals;
   check its recovery_action against native states and actual accepted evidence.
   A newer counter is activity, not necessarily material acceptance progress.
   If all remaining workers are progressing, continue the long native wait.
   If terminal evidence conflicts with native state, reconcile before waiting.
4. Review an inactivity/repeated-failure/budget signal once per material
   checkpoint, not on every intermediate message. Two consecutive empty
   intervals with no observed progress require a bounded diagnosis or explicit
   blocker; do not enter a third blind wait. A known running build or external
   operation with a real completion bound may continue. Do not interrupt,
   duplicate mutable ownership or promote a model solely because time passed.
   If no viable work can advance, return the concrete unfinished scope and
   blocker rather than claiming success or waiting indefinitely.

Before final response, reconcile all required Task IDs against accepted reports,
verification and closure gates. A terminal worker is not necessarily a successful
package. Do not finalize while required ready work remains unassigned; explicitly
report blocked work. Use native confirmation for all observer conclusions.

## Read-only observer

Run the installed runtime/watchdog.py using Python 3.11+ with -B. For example
(substitute exact native worker identities and a UTC timestamp recorded before
dispatch):

    python -B watchdog.py wait --parent PARENT_UUID --worker WORKER_UUID:TURN_UUID --since UTC_TIMESTAMP --timeout 1200 --interval 30 --mode all

The default sessions directory is ~/.codex/sessions. Supply --sessions only
for a trusted local session root. Worker UUID and parent must match session
metadata. Use the exact turn whenever available; otherwise a reused worker
is ambiguous and requires native confirmation. Use mode any only when a
single completion unlocks a real dependency. A bounded foreground caller may
wait for a filtered batch; the observer reads new complete records incrementally,
and produces one compact JSON result. It never writes session logs, launches
models, sends messages, alters Git, or kills/restarts agents. Log records may be
encrypted, incomplete, rotated, or absent; missing evidence is not a failure.
Retain delivery_key in the existing task queue and ignore duplicate advisory
signals for the same turn until material evidence changes. Always confirm
terminal reports with native lifecycle tools. A timeout does not imply a hang.

Repeated identical failed commands (default 3 without a success of that
command or a completed file change) and 15 minutes without observed activity
are review signals only. Unrelated successful reads do not reset failures.
A running command observed in the journal suppresses the inactivity signal.
The observer cannot prove OS process liveness or distinguish all long builds
from hangs; some Codex builds only log completed commands. A snapshot drains
bounded complete records and reports incomplete/unknown evidence as review,
never as a successful completion. It includes activity/response counts and an
advisory budget checkpoint (120 responses or 60 minutes in one assignment).
These are review thresholds, not automatic cutoffs. The main records the last
reviewed checkpoint and checks concrete acceptance progress, not token volume
alone. If ambiguity matters, assign a bounded read-only Luna Investigator
only when spare capacity and evidence justify it. Never infer a reasoning
failure solely from a command exit code or inactivity. Use native process
checks when appropriate. No automatic retry, cancellation, or escalation.

## Native event wake compatibility

    python -B watchdog.py probe --codex <actual executable>

This checks feature presence and activation, not correct delivery. Keep
wake_on_agent_messages disabled/unmodified until isolated live acceptance proves
terminal-event delivery, unload/reload behavior on Windows, no duplicate
wakes, cancellation, and a reliable native-wait fallback. A separate observer
cannot filter Codex internal notifications or resume an unloaded parent by
reading logs. Do not call turn/start, resume, or external thread mutation from
the observer. Native wait remains the default. Do not describe this mode as
zero-wakeup operation; quiet 20-minute waiting still has empty timeouts.
No live automatic-wake guarantee is provided by this fork version.

## Evidence reuse

At startup the assigned owner uses runtime/startup.py --repo PATH (repeat
--repo for relevant roots), or equivalent native checks. Share the timestamp,
verified identity, HEAD, status and evidence reference in worker capsules.
Only the owner captures the full stable-setup snapshot; workers consume it.
Recheck only a changed input, a concrete uncertainty or a required fresh gate.
Combine independent read-only checks in one call; do not reopen a full handoff
or re-run a successful command just because a worker returns. Do not repeat full
environment, remote, topology, or documentation checks without a changed
setup. For current Git state, use --state-only on known roots. Do not infer
ownership, remote freshness, test success, or safe mutation from cached evidence.
Refresh affected facts before mutations and all required acceptance gates.
Use full topology or remote checks when those facts are relevant.

## Premium admission

Default Executor remains Luna Max. After two distinct evidence-led focused
repair attempts on the same material defect without meaningful progress,
the worker returns an exact failure report. Do not count ordinary builds,
tooling/network problems, permission errors, missing inputs, or elapsed time.

On a two-attempt reasoning blocker, require a main-owned admission decision
using runtime/orchestration.py and verified queue facts, even if admission is
denied. Record the reason and next action; do not send the same failing Luna
package back unchanged. At a long-package budget checkpoint, review evidence
and narrow the package or admit a premium role only when justified.
Before admitting a premium worker, apply runtime/orchestration.py using
verified facts and the existing deployment queue. For example:

    python -B orchestration.py --request terra_executor --attempts 2 --reasoning-blocker --ownership-released

Terra High is a focused reasoning repair, not another default executor.
Use its exact ownership and fresh context; one focused solution plus at most
one evidence-led correction, then return a blocker. Reserve Senior Sol High
for demonstrably exceptional architecture, algorithms or logic, or a still
exceptionally difficult blocker evidenced by Terra. Direct Senior admission
requires explicit exceptional complexity. No automatic cascade.

At most one Terra package and one Senior package per substantive Heavy
deployment, never both active together; main excluded. Track admissions in
the existing task queue across follow-ups. A continuation requires the same
Task ID, new evidence, and remaining authorized work. Release overlapping
ownership before reassignment and preserve native capacity and independent
Tester. The admission helper checks supplied facts, not their truth, and is
not an enforcement hook around native spawn tools. It cannot itself launch
a model. Record the admission or denial reason with the task evidence.

## Upstream contribution boundaries

Keep portable observation, lifecycle improvements and startup reuse separate
from SHAREN model/budget defaults and release-channel changes. Propose small
independent upstream patches after comparing tests and measured behavior;
do not include local paths, private logs, credentials or user-specific policy.
The experimental wake feature is a Codex platform concern until an appropriate
supported delivery interface is verified.
