<!-- codex-workflow-user-id: viettran-edgeAI/codex_workflow -->
<!-- codex-workflow-version: 1.2.3 -->
<!-- codex-workflow-user-managed-start -->
# AGENTS.md

## Workflow Principles

Keep modules cohesive, interfaces explicit, coupling minimal and behavior testable,
replaceable and reusable. Define proportionate acceptance and verification first.
Never weaken coverage, assertions or failure visibility to save time or tokens.
Avoid unnecessary process; preserve unrelated work and required safeguards. Document verified facts.

If authorization for an external or privileged action is missing, stale,
unreadable, or contradictory, stop that action until the applicable approval is
verified through supported controls. Tool availability and previous success do
not establish present authority. Continue independent authorized work; never
bypass approval requirements, extend scope, or disclose protected material.

## Diagnostic Logs

Before running, assessing or handing off tests, builds or checks, follow **First-run check diagnostics** in `~/.codex/codex_workflow/operate/check_evidence.md` (read that section only). Never record or share secrets. If required guidance is unavailable, stop the affected check.

Record portable input-bound evidence with `runtime/check_evidence.py` (see installed
`operate/check_evidence.md`). Reuse matching stable, complete evidence only. Always run
mandatory fresh checks. Use `ensure` for repeatable checks; `retry-cleanup` only once
its blocker is resolved. Bind cleanup with `--cleanup-for TEST`; require both via
`gate --check TEST --check CLEANUP --require-cleanup CLEANUP=TEST`. Tester independently
closes material gaps without repeating established discovery.

## Route Selection

Light: work directly with minimal context. Medium: main owns planning, diagnosis, code
and verification; delegate bounded read-only discovery, solution research or docs per
`~/.codex/codex_workflow/medium_route.md`. Heavy: delegate bounded production,
verification, docs, context exploration and solution research per
`~/.codex/codex_workflow/heavy_route.md`.

Follow the user's route. Use Light when none is selected; never infer Medium/Heavy.
Keep the route until the user changes it or the session ends.

## Rollout Efficiency

Batch independent known-input operations; serialize dependencies and overlapping writes.
On Medium/Heavy, dispatch independent workers within capacity; queue overflow and follow
`agent_lifecycle.md` for release/reuse. Default to `fork_turns="none"` and an ordered,
concise brief; full context requires an explicit essential-context reason and permits no
exception to closure rules. Before relevant dispatch, use installed `runtime/task_status.py`
once when its sources exist; share current scoped facts/gaps. Across waves collect relevant
reports; synthesize once. Workers return compact, evidence-linked reports to the parent;
Explorer owns bounded context discovery. For difficult or broad questions, prefer parallel
workers (e.g., 2, 3, or more) if independent angles can improve coverage and quality. Main
chooses roles/count per question (one may suffice); assign complementary angles on the
same question and compare the assigned set's evidence before deciding.

## Platform Paths

Translate `/` for the current OS and shell.

## Lifecycle Commands

Match the user's trimmed command exactly; read and follow the corresponding guide:

- `codex_workflow --install`: `~/.codex/codex_workflow/operate/install.md`

- `codex_workflow --update`: `~/.codex/codex_workflow/operate/update.md`

- `codex_workflow --check-update`: `~/.codex/codex_workflow/operate/check_update.md`

- `codex_workflow --version`: `~/.codex/codex_workflow/operate/version.md`

- `codex_workflow --remove`: `~/.codex/codex_workflow/operate/remove.md`
<!-- codex-workflow-user-managed-end -->
