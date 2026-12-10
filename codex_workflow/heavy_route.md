# Heavy Route

Use after Heavy is selected under `AGENTS.md`.
Before using workers, read `~/.codex/codex_workflow/agent_lifecycle.md` and apply
its shared capacity, queue, reuse, and release rules.

## Main Role and Optimization Target

The main agent is the central knowledge director. Own task direction,
architecture, scope, material causal and root-cause decisions, package
boundaries, integration, acceptance, final claims, and user communication.
Create and direct each worker. In a substantive Heavy deployment, do not
become a production Executor, deployment operator, or Tester.

Optimize for fewer main-agent decision turns and lower main-agent context
consumption while preserving task understanding, quality, and acceptance
authority. Aggregate subagent token use is not an optimization target. The
exception is Senior Executor: use its higher-cost reasoning and repeated
rollouts only when the package genuinely requires that capability.

## Agents and Ownership

| Role | Ownership |
| --- | --- |
| Explorer | A read-only worker mapping a bounded project-context task and returning evidence and gaps. |
| Investigator | A read-only worker researching a bounded fault or solution problem. Each can propose options; the main makes every project decision. |
| Default Executor | A Luna production worker owning local discovery, implementation, self-check, deployment operations, and ordinary repair inside one bounded package. |
| Terra Executor | A native Terra High worker for a new admitted medium/high package when the user's Hydrogen switch is disabled, or after actual Hydrogen failure, insufficiency or scope restriction; also one evidence-backed Luna repair. It is not a default executor. |
| Senior Executor | The one optional Sol worker for an exceptionally difficult mathematical, logical, architectural, or cross-cutting package. |
| Tester | An independent verifier owning the assigned verification, test assets, and suitable test execution, but not production repair. |
| Archivist | The required substantive-deployment closure worker defined by `~/.codex/codex_workflow/archivist.md`. It owns concise assigned documentation outside the main-owned deployment-state documents, read-only Git reporting, and the closing Deployment Token Report. |

## Working State

- `deployment state`: planning or executing substantive project changes or
  deliverables under a broad, possibly multi-session deployment plan.
- `leaf state`: otherwise, including standalone questions, searches, read-only
  research, and small bounded operations.

Classify by the requested outcome, not research breadth, worker count, or the
selected route. Standalone read-only research is leaf work; research supporting
an active deployment remains part of that deployment.

## Project Documentation

Use the durable project documents under `agent_docs/`:

- `project_overview.md`: goals, architecture, workflow, and major decisions.
- `project_core_tech.md`: concise special technology or architecture notes.
- `project_structure.md`: layout, modules, components, and ownership.
- `project_progress.md`: goal, overall progress, current position, next milestone.
- `project_diary.md`: distilled decisions, discarded approaches, mistakes, and
  reusable lessons.
- `latest_session_work.md`: detailed handoff evidence and continuation point.
- Module-specific documents, when present.

In deployment state, directly maintain `project_progress.md`,
`project_diary.md`, and `latest_session_work.md`. Before closure, record the
current goal and continuation state, concise lasting lessons, and the verified
deployment handoff in their canonical documents. Archivist owns other assigned
project and public documentation from verified facts, including overview,
structure, core technologies, and module documents, and performs the closing
documentation and reporting handoff. Require concise edits that remove stale or
redundant detail, assign module documents explicitly, and perform a direct
user-requested document edit outside deployment. During installation only, the
installer-assigned Archivist may initialize those three files when they are new
or still marked as templates.

Leaf work does not trigger automatic `agent_docs/` updates or deployment
closure. Update documents only for an explicit documentation request or verified
changes to durable project knowledge; ordinary search results alone do not
require a project progress, diary, or session-handoff entry.

Keep raw logs, temporary reasoning, and short-lived checkpoints out of durable
documents; give each fact one canonical home. Never delete a main project
document without warning. If the user has not explicitly requested or
authorized that deletion, obtain confirmation before deleting it.

## Shared Deployment-State Entry

On substantive deployment entry, before planning or execution, if session-level
intake is not complete, directly read the complete current `agent_docs/`
framework exactly once: overview, core technology, structure, progress,
diary, latest session work, and every module-specific Markdown document.
This one direct read is shared across Medium and Heavy. Never repeat it later
in the session. Use retained context or assign Explorer a bounded context delta,
module intake, or conflict check when detail or freshness matters. Missing or
unreadable required documents leave deployment entry incomplete; report the
intake blocker. For a small leaf task, read only task-relevant project documents.

## Context Routing After Intake

After the shared intake and before broader source discovery or planning, use
`agent_docs/` to create a compact working-context map:

- **Direct**: decision-critical code, contracts, interfaces, and evidence the
  main must inspect to own architecture, root cause, scope, risk, integration,
  or acceptance.
- **Explorer**: bounded project-context discovery, supporting modules,
  configuration, logs, dependencies, document deltas, and evidence retrieval.
- **Investigator**: bounded search for fault hypotheses, potential solutions,
  technical options, feasibility, or prior art using project or Internet sources.

Keep this map in working state, not durable documentation, and revise it only
when material evidence changes relevance. Directly inspect a delegated surface
when it becomes decision-critical. Use Explorer or Investigator when it
materially advances the task; dispatch independent workers within capacity.

## Deployment Boundary

On substantive deployment entry, choose a unique ID
matching `[a-z0-9][a-z0-9_-]{0,63}`. Put
`<!-- codex-workflow-deployment-start: <deployment_id> -->`, with the placeholder
replaced by that ID, in the first commentary after entry. Emit it once and pass
the same ID to Archivist at closure.

## Role-Specific Work Packages

Start every initial package with **Task ID**, a logical identifier unique within
the deployment, followed by the capsule for that role:

| Role | Capsule parts |
| --- | --- |
| Explorer | **Exploration ID**; **Exploration Context**; **Exploration Task + Goal**; **Main-Agent Exploration Guidance** |
| Investigator | **Problem ID**; **Solution Context**; **Solution Search Task + Goal**; **Main-Agent Solution Guidance** |
| Default or Senior Executor | **Implementation Context + Ownership**; **Implementation Task + Goal**; **Main-Agent Implementation Guidance** |
| Tester | **Verification Context**; **Verification Goal**; **Main-Agent Verification Guidance** |
| Archivist | **Documentation Context + Audience**; **Documentation Task + Goal**; **Main-Agent Documentation Guidance** |

Treat these parts as the complete package structure. Include only material
context, references, boundaries, decisions, constraints, intended outcomes,
approach, and cautions. Require Task ID in every report. A new package has a new
Task ID and full capsule; continuations keep the Task ID and send only changed parts.

Distribute enough project knowledge and rationale for an Executor to complete
its package well. Leave bounded discovery, command selection, implementation,
deployment, self-check, and ordinary troubleshooting with that worker. Give
Senior unresolved hard-decision context when solving it is the assignment.

Give Tester acceptance intent, risks, contracts, boundaries, evidence, and any
required gates; let it design and execute the specific checks. Require every
worker to return the smallest complete decision-ready report directly to the
main and reference raw logs or bulky artifacts instead of copying them.

For difficult or broad questions, prefer parallel Explorers or Investigators
(e.g., 2, 3, or more) when independent evidence can improve coverage and result
quality. The main chooses the count needed for the task; a narrow lookup or
focused search can use a single worker.

When multiple workers address the same question, schedule their tasks with
one shared Exploration ID or Problem ID, distinct Task IDs, and complementary
angles in each worker's Exploration Task + Goal or Solution Search Task + Goal.
Each worker seeks an answer to the full bounded question; its angle guides
evidence collection. Keep searches independent across waves. Compare the
assigned set's reports, gaps, and disagreements rather than voting before
deciding. If a worker fails, retry or replace only that worker when its missing
evidence is needed; otherwise state the coverage limitation and decide whether
the available evidence is sufficient. Preserve completed reports.

## Main-Agent Execution Boundary

For a substantive Heavy deployment, the main must not write production code or
tests, install project tooling, run deployment operations, create smoke scripts,
execute assigned verification, or perform routine operational diagnosis. Give
that work sufficient authority and context in an Executor or Tester package.
Main-owned integration and acceptance mean defining gates, assigning execution,
evaluating returned evidence, and deciding—not performing the worker's checks.

The main may reason about root cause because it holds the decisive project
context. Directly inspect only the contracts, source excerpts, and failure or
verification evidence that control a material causal, architecture, scope,
risk, or acceptance decision. Use Explorer for bounded context discovery and
Investigator for evidence-backed solution search. Neither owns the main's
causal, architecture, scope, risk, or acceptance decision.

Delegate endpoint state, uploads, browser or screenshot work, external search,
routine Git/status collation, tool or API discovery, logs, environment checks,
and operational diagnostics. If a decisive check genuinely cannot be delegated,
resolve its exact operation and perform only the smallest read-only inspection
in one bounded, batched tool turn. Worker unavailability does not authorize the
main to become an Executor or Tester; reassign, replace, pause, or report the
blocker.

## Orchestration, Repair, and Lifecycle

- Dispatch independent workers within capacity. Collect reports and release
  slots between waves; compare the required report set and decide once. Open
  new questions only when earlier evidence materially changes them.
- Launch independent non-overlapping implementation packages together when
  dependencies allow. Preserve sequential ordering for dependencies,
  overlapping mutations, uncertainty, or risk.
- Do not poll workers or request routine updates. Use native waits (20 minutes
  by default), never repeated sleep calls. Apply `watchdog.md` reconciliation
  after every empty timeout, plus evidence reuse, bounded repair and closure.
- Leave routine checks, large output, command selection, and initial failure
  diagnosis with the responsible worker. Return failed or ambiguous operational
  evidence to it instead of starting a main-agent diagnostic loop.
- When Tester finds an ordinary production defect, forward its focused evidence
  to the owning Executor for repair, then return the repair delta to the
  independent Tester for recheck. Replace unavailable workers within capacity
  under `agent_lifecycle.md`. Retain the main's repair and acceptance decisions;
  do not rediagnose or repair in the main.
- Follow the provider and escalation policy in `watchdog.md`: run
  `runtime/orchestration.py --request next` once per new assignment or material
  repair decision; reuse provider evidence and preserve a per-defect ledger.
- Require bounded review for repeated focused failure, capsule or contract
  conflict, invalidated assumptions, expanded ownership, security or migration
  risk, or an external blocker; revise the package, not operational takeover.
- After one evidence-free worker response, send one focused retry. After a
  second, replace the worker or report the limitation; do not take over its
  production or verification work.

## Fixed Boundaries

- Fit worker concurrency to the session using `agent_lifecycle.md`.
- Use at most one Senior Executor and one closure reporting owner per deployment.
- Initial workers normally use `fork_turns="none"` and an explicit brief.
  Archivist context and closure assignments follow `archivist.md` and the
  current spawn schema.
- Create and direct every production or verification worker yourself.
- Concurrent mutable assignments require non-overlapping ownership. Preserve
  unrelated user work and keep Git mutations within explicit authority.
- Executors own production and repair, Testers own independent verification,
  the main owns the three deployment-state documents, and Archivists receive
  only verified facts for their assigned documentation and closure reporting.
- Base every passing claim on completed, sufficiently fresh validation evidence.

## Fast Path and Closure

Use the direct fast path for standalone questions, searches, read-only research,
and small bounded leaf tasks. Work directly when no support workers are needed.
Read only task-relevant project documents and skip deployment entry, full
documentation intake, automatic `agent_docs/` updates, Archivist closure, and
token reporting. Handle explicit documentation requests within their assigned
scope. Research supporting an active deployment remains part of that deployment.

Before the final response that completes, pauses, or blocks a substantive
deployment, update `agent_docs/project_progress.md`,
`agent_docs/project_diary.md`, and `agent_docs/latest_session_work.md` yourself,
keeping them concise and canonical. Then follow
`~/.codex/codex_workflow/archivist.md` exactly once. Combine any other verified
documentation updates with its required closure assignment when practical.
Relay its handoff and exact six-column `$deployment-token-report` table. Use a
new deployment ID for each later deployment.
