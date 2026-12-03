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
bounds. A genuine completion can return early. After an empty timeout with no
new decision or mandatory action, repeat the long wait directly; do not query
every worker or read its transcript. Use list_agents only for actual state
uncertainty. A completed worker can be reused or released only under
agent_lifecycle.md. Do not silently substitute a generic shell wait for native
parent-child result delivery.

## Optional read-only observer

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

Repeated identical failed commands (default 3 without intervening success or
file changes) and 15 minutes without observed activity are review signals only.
A running command observed in the journal suppresses the inactivity signal.
The observer cannot prove OS process liveness or distinguish all long builds
from hangs. If ambiguity matters, assign a bounded read-only Luna Investigator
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
verified identity and relevant state in worker capsules. Do not repeat full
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
