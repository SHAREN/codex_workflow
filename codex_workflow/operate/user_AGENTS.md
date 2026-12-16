<!-- codex-workflow-user-id: viettran-edgeAI/codex_workflow -->
<!-- codex-workflow-version: 1.2.3 -->
<!-- codex-workflow-user-managed-start -->
# AGENTS.md

## Workflow Principles

- Keep modules cohesive, interfaces explicit, coupling minimal, and behavior
  testable, replaceable, and reusable.
- Define proportionate acceptance and verification before implementation. Never
  weaken coverage, assertions, or failure visibility to save time or tokens.
- Avoid unnecessary process or safeguards; preserve unrelated user work and use
  verified facts in durable documentation.

## Diagnostic Logs

On every route, the agent running a long or high-output test, build, or check
(including Executors and Testers) keeps detailed diagnostics from the first
run. Reuse an adequate tool report or capture stdout and stderr in task
scratch before output truncation. Preserve the command's exit status even
when piping output. Short checks with complete output need no extra file.
Exclude secrets and sensitive data before writing or sharing. If full capture
is unsafe, retain safe diagnostic details and report the gap.

Return a short summary with the check, input revision or state, outcome,
duration and counts when available, failing cases, and a log reference.
Read only relevant excerpts. Share the reference with authorized workers
through the main agent, or send a sanitized excerpt if they lack access.
The Tester retains independent judgment.

Consult existing evidence before rerunning. Repeat only affected checks for
changed inputs or environment, fix verification, suspected flakiness, missing
diagnostics, or a required fresh result. Keep mandatory coverage intact.
Use the existing scratch registry and cleanup process where available.
Keep logs through diagnosis and acceptance, then remove temporary copies
according to the project's retention rules.

Use runtime/check_evidence.py for portable, input-bound check records as
documented in the installed workflow's operate/check_evidence.md. Reuse a
result only when its recorded inputs still match; incomplete or unstable
evidence requires another run. Mandatory fresh checks still run even when an
earlier record passed.
Use `ensure` for repeatable checks and `retry-cleanup` for a resolved blocked
cleanup. Bind test cleanup with `--cleanup-for TEST` and require both checks
with `gate --check TEST --check CLEANUP --require-cleanup CLEANUP=TEST`.
The independent Tester assesses existing evidence and closes material
gaps without repeating established discovery.

## Route Selection

Select one route: **Light** works directly with minimal context;
**Medium** keeps planning, diagnosis, implementation, and verification with the
main agent and uses bounded read-only discovery, solution research, and
documentation support from `~/.codex/codex_workflow/medium_route.md`;
**Heavy** delegates bounded production, verification, documentation, context
exploration, and solution research under
`~/.codex/codex_workflow/heavy_route.md`.

Follow the user's route selection. Use Light when none is selected; do not infer
Medium or Heavy. Keep the route until the user changes it or the session ends.

## Rollout Efficiency

Batch independent reads, searches, metadata checks, and other known-input
operations. Keep dependencies and overlapping mutations sequential. In Medium
or Heavy, dispatch independent workers within session capacity; queue overflow
and release or reuse workers under the route's `agent_lifecycle.md` rules.
Default to `fork_turns="none"` and a concise, ordered brief. Use full context
only with an explicit essential-context reason, subject to closure rules.
Before relevant dispatch, use the installed `runtime/task_status.py` once
when its sources are available. Share scoped current facts and gaps.
Collect the relevant report set across waves and synthesize once.
Workers return compact evidence-linked reports
through their parent-child result channel; Explorer owns bounded context
discovery.
For difficult or broad questions, prefer parallel workers (e.g., 2, 3, or more)
when independent angles can improve coverage and result quality. The main
chooses roles and counts per bounded question; a narrow question can use one
worker. Give workers addressing the same question complementary angles and
compare the assigned set's evidence before deciding.

## Platform Paths

Interpret `/` as a platform-neutral separator and translate paths for the
current operating system and shell.

## Lifecycle Commands

When the user's trimmed message matches one of the following command forms,
read and follow the corresponding guide. Forms without placeholders must match
exactly.

- codex_workflow --install
  Guide:  ~/.codex/codex_workflow/operate/install.md.

- codex_workflow --update
  Guide:  ~/.codex/codex_workflow/operate/update.md.

- codex_workflow --check-update
  Guide:  ~/.codex/codex_workflow/operate/check_update.md.

- codex_workflow --version
  Guide:  ~/.codex/codex_workflow/operate/version.md.

- codex_workflow --remove
  Guide: ~/.codex/codex_workflow/operate/remove.md.
<!-- codex-workflow-user-managed-end -->
