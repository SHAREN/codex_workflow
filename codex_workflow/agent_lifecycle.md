# Agent Capacity and Lifecycle

Use as the main agent before creating or resuming workers in Medium, Heavy,
installation, or deployment closure. Apply the current session's tool schema
and capacity; worker role definitions do not require resident workers.
Capacity depends on the current host and session. For example, four total slots
allow three workers when the main occupies one.

## Capacity

- Convert applicable session, tool, and effective platform limits to worker
  budgets, then use the lowest. A limit stated as total agents includes the
  main; four total slots allow three workers. A limit explicitly excluding the
  main is already a worker budget.
  If no capacity is exposed, start with at most three workers and reduce that
  budget on a capacity rejection. Do not probe by launching excess workers.
- Distinguish active-turn limits from open-thread limits. An idle or completed
  worker may still occupy an open-thread slot. Count all workers charged to the
  session, including retained workers and descendants outside the current set.
  If occupancy semantics are unspecified, count retained threads until the host
  confirms their capacity is reusable. Keep workflow workers as direct children
  of the main.
- Choose total task count for coverage and ownership, then fit simultaneous
  work into available capacity. Queue overflow; a larger task set does not
  require all its workers to coexist. Platform configuration cannot override a
  stricter session limit. Do not raise limits to make a route work.
- When open threads consume slots and no release operation exists, plan room
  for all required roles before starting optional support. Roles depend on the
  task: reserve Tester only when independent verification is required, and
  Archivist for installation or substantive deployment closure. A Heavy
  deployment needing Executor, Tester, and Archivist must leave room for all
  three identities. Leave future slots unallocated until needed, reuse matching
  roles, and limit optional support to the remaining capacity.
  If required roles cannot fit and slots cannot be released, report that
  capability blocker before starting work that depends on them.

## Worker Briefs

Before dispatch, the main agent writes the brief itself without calling a
separate model. Use the role's existing capsule. Make each new assignment
self-contained for a less experienced worker with no prior conversation.
Remove stale, unrelated, and repeated details. Let the task determine length.

For a continuation, send only changed task context and relevant evidence. For a
new or replacement worker, include applicable rules inline if it cannot access
their source; do not paste entire guides. Pass user corrections immediately and
verify only affected rules after a source change or context loss. Preserve
explicit intake and fresh checks.

1. State the current goal, user corrections, applicable constraints, and what
   the worker owns and must leave untouched.
   Before relevant dispatch, use the installed `runtime/task_status.py --project
   <root>` once when its sources are available. Supply applicable evidence and
   task database paths as needed. Share scoped current facts, evidence references
   and gaps. Refresh affected facts after input changes or when a gate requires
   fresh evidence. A snapshot does not establish live PR readiness.
2. Give the verified starting state, precise references, and relevant checks
   already passed with their input versions. Distinguish open questions from
   established facts. For long or high-output checks, pass relevant log
   references and the applicable Diagnostic Logs rules from `~/.codex/AGENTS.md`
   to any worker that lacks them.
3. Give ordered steps and the expected result of each. Explain how to judge
   success and who owns any remaining checks. Leave role-specific choices to
   the worker.
4. Tell the worker to stop the affected step and flag the missing input if
   it cannot obtain required information within scope. Request a concise
   report with Task ID, outcome, evidence references, check results, and gaps.

For a task that can release dependent work before it finishes, preplan the
consumer and include the milestone ID, producer, stable version, release
condition, evidence location, forbidden steps before release, and notification
channel in the brief. Distinguish preparation that may start on a stable
artifact from final acceptance that still requires independent checks.
Require immediate notification to the active main when the milestone becomes
ready, blocked, or withdrawn, with ID, version, status and evidence. Use a
script only when delivery to the active main is already proven. Otherwise
require the worker to notify through a supported channel. If neither early
channel is supported, split critical work at a shorter terminal handoff. The
final report accounts for planned transitions and preserves evidence. Workers
never dispatch consumers or coordinate directly with other workers.

For Archivist assignments, the context rules in `archivist.md` and the
installation guide take precedence. Otherwise default to `fork_turns="none"`.
Use `fork_turns="all"` only with an explicit reason identifying essential
context the brief and references cannot convey, and only when sharing it
preserves worker independence. Deployment closure follows `archivist.md`.

Include acceptance evidence and the remaining gate in the initial capsule.
Forward relevant terminal evidence with the next dependent brief. Delegate a
continuing issue as one bounded package covering diagnosis, repair and relevant
checks, with independent acceptance owned by the Tester.

For repeatable checks, share the exact `check_evidence.py ensure` argv and
check ID with the Executor, Tester and finish gate. Put the same argv in the
finish test plan to reuse an unchanged passing check. Declare complete inputs
and actual versions only when verified. Run affected checks after changes and
use `--fresh-required` only when the gate requires it. Bind cleanup with
`--cleanup-for TEST` and require both checks with `gate` and
`--require-cleanup CLEANUP=TEST`. Preserve nonzero results and diagnostic links.

## Dispatch and Release

When dependencies, milestones, or capacity can change during work, the main
must evaluate the existing queue with `workflow.py ready-work --plan FILE`
after a relevant event and before dispatch. Use `--plan -` for UTF-8 JSON on
stdin. This read-only advice never launches work. The main owns permission,
reservation, dispatch, and reconciliation. Use the existing queue for claims.
Run the installed `~/.codex/codex_workflow/runtime/workflow.py` with Python
and the arguments `ready-work --plan FILE`.
Reserve each returned task and full input-version map before sending it.
Record an uncertain send as uncertain until its outcome and ownership are known.
Retain completed claims to suppress repeats for the same inputs. Reissue a
blocked or withdrawn milestone with a new version. Late signals for an old
version cannot reopen it. Reconcile already dispatched work before replacing it.
An ordinary `progress` signal carries status only. It cannot release a task or
revoke valid readiness. Only `ready` with evidence releases a matching
milestone, and matching `blocked` or `withdrawn` signals prevent release.

The main supplies the verified worker budget, charged slots and occupied
exclusive resources. Count a producer until its slot is truly released, and
include retained threads or descendants when the host charges them. Use the
lowest applicable verified limit. If capacity is unknown, start with at most
three workers and reduce on rejection. Never launch probes to discover capacity.
If the host verifies six or ten worker slots, use that budget without an
arbitrary three-worker cap. Zero available slots means no dispatch.

For example, the following plan has one eligible consumer and one occupied
producer slot.

```json
{"milestones":[{"id":"design","producer":"E","version":"v1"}],
 "signals":[{"id":"design","producer":"E","version":"v1","state":"ready","evidence":"ref"}],
 "tasks":[{"id":"T","requires":["design"],"eligible":true,"resources":["src"]}],
 "capacity":{"budget":6,"charged":1,"occupied":[]},"claims":[]}
```

This returns `{"ready":[{"task":"T","inputs":{"design":"v1"}}],
"deferred":[],"remaining_slots":4}`.

Tasks are in priority order and all listed requirements must match the planned
producer and version with ready evidence. Matching blocked or withdrawn signals
override ready signals for that version. Stale and unknown signals are ignored.
The output contains `ready` proposed task/input claims, `deferred` tasks with
reasons, and `remaining_slots` after the proposals. Claims have `task`, `inputs`
and `state` of `claimed`, `uncertain`, or `completed`. Active and uncertain
claims block the same task across versions. Completed claims block matching
input maps. Proposed tasks cannot share an exclusive resource. Supply `charged`
and `occupied` from current host and ownership evidence, including work that
has not yet released its resources and reservations or workers outside the
plan. The advisory counts distinct active or uncertain claims as a minimum
charge and reserves resources of those tasks when present in the plan.
Do not treat proposals as actual dispatches.

`capacity` means the task is otherwise eligible, its dependencies are ready,
it has no existing blocking claim, and its exclusive resources are free.
Keep `dependency`, `ineligible`, `claimed`, `uncertain`, `completed`, and
`resource` distinct from capacity-only waits. In the existing working queue,
record the confirmed milestone/version and evidence, then the actual start or
the deferred reason. On release, record the elapsed time spent waiting solely
for capacity, excluding intervals with another blocker. Keep records compact
and limited to these facts and identifiers.

While waiting, pre-stage independent read-only inputs that are already
authorized, and batch permitted checks where useful. Preserve required fresh
and safety gates at their specified points. Use completion and milestone events
to resume the queue; avoid repeated status-only polling. Do not start a consumer
before its release condition or bypass independent final acceptance.

After a milestone, block, or withdrawal notification, validate its evidence,
update the queue and re-evaluate once. Check the queue before waiting and at
release or final handoff. Prioritize work that determines the overall finish
time, and launch newly eligible consumers without waiting for an active
producer or its group to finish. Limit invalidation to affected downstream
work. Keep working on independent tasks while waiting for real events. Plain
handoffs without dependencies or changing capacity need no CLI call. Do not
poll, send status-only requests, or wait for unstarted tasks.
If an event is delivered twice, the existing claim prevents another send.
If ownership or delivery is uncertain, reconcile before retrying. Independent
verification and all existing approval gates still apply.

1. Keep a compact working queue of Task IDs, role, ownership, dependencies,
   worker identity, and state. Use retained context, not a new durable ledger.
2. Dispatch ready, independent tasks together up to available capacity. Wait
   for their reports using lifecycle events or an appropriate wait. Save each
   compact report and its evidence references before releasing the worker.
3. Reuse an idle worker only for compatible work in the same role. Send a full
   capsule with a new Task ID for a new package; a continuation keeps its Task
   ID and receives only the delta. Independent Explorer or Investigator angles
   on the same question require fresh worker contexts, full capsules, and
   distinct Task IDs, including across waves. Do not reuse a context containing
   another angle's findings as independent coverage. If a fresh context cannot
   be admitted, queue that angle or report the coverage gap for the main's
   sufficiency decision. Preserve Executor/Tester separation; do not relabel a
   worker to change its role.
4. Release workers that are no longer needed before creating replacements or
   changing role mix. If the host exposes `close_agent` or an equivalent thread
   release, close finished workers and confirm release before reusing their
   slots. Completion alone is insufficient for an open-thread limit. With an
   active-turn limit, a terminal turn releases its running slot; keep the idle
   identity only when useful and use the host's supported follow-up operation.
   Interruption is not proof of thread release; neither is runtime unloading.
5. Start the next queued tasks as capacity becomes available. A research set
   can span several waves; preserve independent searches and compare the full
   required set once before deciding. Never wait for an unstarted queued task
   as a condition for freeing the slots it needs.

For example, seven independent tasks under four total slots run in waves of
at most three, three, and one worker when slots can be released or compatible
workers reused. With one releasable worker slot, Heavy can run an Executor,
save its report and release its slot, then create an independent Tester.
If repair is needed after closing the Executor, recreate the same role
with its task capsule, current state, and failure evidence; do the same for a
closed Tester on recheck. Worker identity retention must not block progress.

## Long-running command waits

Treat a running command as one process with one retained session ID. If its
runtime fits the foreground tool window, keep it attached and set the initial
yield to the longest safe duration allowed by the current tool schema. If the
tool returns a session ID, continue waiting on that same ID. Prefer an exit
notification when the interface provides one; otherwise use one appropriately
long wait, bounded by the command's real deadline and the tool's limit. Set the
outer tool-request timeout long enough to cover the selected inner wait. A
longer wait returns early when output or process exit arrives, so it preserves
early error handling. Do not relaunch the command or send repeated short empty
`write_stdin` polls. No output is not evidence that the process failed or
stopped.

In Code Mode, retain the complete tool result. Printing only `output` can lose
the session ID and exit code. The following example starts the command once and
waits on the same session automatically. Append
`text(await runOnce(COMMAND))` with the actual command to the `functions.exec`
code. Use `// @exec: {"yield_time_ms": 120000}` on its first line and use
`functions.wait` on the returned cell ID if the cell is still running.

```js
async function runOnce(cmd, {interactive = false, budgetMs = 600000} = {}) {
  let r;
  try {
    r = await tools.exec_command({cmd, yield_time_ms: 30000,
      max_output_tokens: 10000, ...(interactive ? {tty: true} : {})});
  } catch (error) {
    return {state: "unknown", error: String(error)};
  }
  return await collectProcess(r, {interactive, budgetMs});
}

async function collectProcess(r, {interactive = false, budgetMs = 600000} = {}) {
  const deadline = Date.now() + budgetMs;
  const output = [];
  let lastId;
  for (;;) {
    if (!r || typeof r !== "object") return {state: "unknown", session_id: lastId, output};
    if (r.output) output.push(r.output);
    if (Number.isInteger(r.exit_code)) {
      return {state: "finished", exit_code: r.exit_code, output};
    }
    const id = r.session_id;
    if (id == null) return {state: "unknown", session_id: lastId, output};
    lastId = id;
    const remaining = deadline - Date.now();
    if (interactive || remaining < 5000) return {state: "pending", session_id: id, output};
    try {
      r = await tools.write_stdin({session_id: id, chars: "",
        yield_time_ms: Math.min(120000, remaining), max_output_tokens: 10000});
    } catch (error) {
      return {state: "unknown", session_id: id, output, error: String(error)};
    }
  }
}
```

Use the result's `state`, `exit_code`, `session_id` and `output` together.
For `pending`, retain the ID and output and resume `collectProcess` with
`{session_id: ID, output: ""}` or use `write_stdin` on that ID. For `unknown`,
inspect the existing session or operation evidence before any new execution.
A tool error or missing result does not establish that the command stopped.
Never relaunch a cleanup-bearing or otherwise non-idempotent command to recover
its output. For interactive commands, pause for input and send it to the same
session. Prefer safe task logs for high-output commands, preserving the exit
code and excluding sensitive data.

Interpret the final result, not an empty wait window:

| Result | Interface evidence | Action |
| --- | --- | --- |
| Success | Final exit code is `0`. | Continue with the result. |
| Failure | Final exit code is nonzero, with command output. | Preserve and report the failure. |
| Wait limit | The same session ID remains and there is no exit code. | Wait again or cancel through that session; do not relaunch the command. |

Only call it a command timeout when the command itself reports one. Keep an
interactive session attached and send needed input through it. `wait_agent` is
for workers, not shell processes. Use the matching wait for each handle:
`write_stdin` for a unified-exec session ID, `functions.wait` for a still-running
`functions.exec` cell ID, and `wait_agent` for a worker ID.

## Worker readiness

When completion races with a wait or its set is uncertain, make one read-only
observation of the relevant outstanding worker turns. Match each worker and turn
exactly. Collect terminal reports first, including aborted turns, and confirm
native ownership and release separately. Missing, mismatched, or uncertain
observations require native state reconciliation before waiting. Only wait on
confirmed active turns. A turn may still finish after the check, so use the
native wait result to confirm what happened. An empty set needs no wait.

The example uses synthetic inputs to illustrate the decision. `complete` and
`certain` must be true for a confirmed observation. The fields do not represent
a platform API.

```js
function planWait(outstanding, snapshot) {
  if (!Array.isArray(outstanding)) return "reconcile";
  if (outstanding.length === 0) return "no_wait";
  if (snapshot?.complete !== true || !Array.isArray(snapshot.workers)) return "reconcile";
  const seen = new Set();
  let terminal = false;
  for (const pair of outstanding) {
    const {worker, turn} = pair ?? {};
    if (typeof worker !== "string" || !worker || typeof turn !== "string" || !turn) return "reconcile";
    const key = JSON.stringify([worker, turn]);
    if (seen.has(key)) return "reconcile";
    seen.add(key);
    const matches = snapshot.workers.filter(w => w?.worker === worker && w?.turn === turn);
    if (matches.length !== 1 || matches[0].certain !== true) return "reconcile";
    const {status} = matches[0];
    if (status === "completed" || status === "aborted") terminal = true;
    else if (status !== "active") return "reconcile";
  }
  if (snapshot.workers.length !== seen.size) return "reconcile";
  return terminal ? "collect" : "wait_active";
}
```

Carry progress and the last reviewed checkpoint across follow-ups of the same
Task ID and defect. Keep independent tasks separate. Assess progress against
the remaining acceptance criteria and record distinct failed approaches before
declaring a reasoning stall. Response counts alone do not establish a stall.
Reconcile an unresolved handoff and confirm ownership release before assigning
the remaining work. For commands, use the bounded process wait above and
readiness signals for external work, without repeated short sleeps.

## External merge and release waits

For a project with an enabled Mergify integration, bind only the owning task's
reviewed PR and exact head to the runtime's `merge-task` command.
Bind the repository's exact required GitHub Actions checks with repeatable
`--required-check` arguments (legacy default: `pr-preflight`). Missing,
ambiguous, spoofed, or non-successful checks cannot make a task ready. Keep the
database outside the checkout and preserve it across restarts. Poll with the
deterministic CLI or an approved host scheduler, not a worker or repeated model
turns. A waiting result requires no reasoning. Consume pending actionable
events only after checking task ID and head, and acknowledge the event after
handling. Explicitly rebind a reviewed new head; never silently adopt another
PR. An attested merge completes a merge goal, not a deployment/verification
goal. For the latter, perform the project's separate exact-release and runtime
acceptance checks. This CLI does not launch agents, post queue commands, or
authorize changes. See the runtime architecture document for command examples.

## Capacity Failure and Closure

On a capacity rejection, preserve successful dispatches and reports, queue the
rejected task, and stop spawning until a turn finishes under an active-turn cap
or thread release is confirmed under an open-thread cap. Retry only after that
capacity change; do not repeat an unchanged spawn or treat slot exhaustion as a
worker's evidence-free response. If the
host offers no release operation, reuse compatible idle workers when possible.
If a required role still cannot run, report the exact capability blocker and
unfinished work without claiming completion or changing route ownership.
Medium keeps production and verification with the main; Heavy keeps them with
Executors and Testers even under reduced capacity.

Before installation documentation or substantive deployment closure, collect
relevant reports and admit one Archivist within the active budget. Under an
active-turn cap, completed turns suffice even when their threads are retained
and no close operation exists. Close finished threads only when an applicable
open-thread cap requires their release and the host supports that operation.
Create required roles only when their tasks are ready. Wait for the required
documentation and reporting handoff, preserve it, and release the Archivist if
supported.
