<!-- codex-workflow-user-id: viettran-edgeAI/codex_workflow -->
<!-- codex-workflow-version: 1.2.4-sharen.4 -->
<!-- codex-workflow-user-managed-start -->
# AGENTS.md

## Workflow Principles

- Keep modules cohesive, interfaces explicit, coupling minimal, and behavior
  testable, replaceable, and reusable.
- Define proportionate acceptance and verification before implementation. Never
  weaken coverage, assertions, or failure visibility to save time or tokens.
- Avoid unnecessary process or safeguards; preserve unrelated user work and use
  verified facts in durable documentation.

## Route Selection

Select one route: **Light** works directly with minimal context;
**Medium** keeps planning, diagnosis, implementation, and verification with the
main agent and uses bounded read-only discovery, solution research, and
documentation support from `~/.codex/codex_workflow/medium_route.md`;
**Heavy** delegates bounded production, verification, documentation, context
exploration, and solution research under
`~/.codex/codex_workflow/heavy_route.md`.

Follow the user's explicit route selection. Use Heavy when a new session has no
route override. Keep the selected route until the user changes it or the
session ends; the next session returns to Heavy by default.

## Rollout Efficiency

Batch independent reads, searches, metadata checks, and other known-input
operations. Keep dependencies and overlapping mutations sequential. In Medium
or Heavy, dispatch independent workers within session capacity; queue overflow
and release or reuse workers under the route's `agent_lifecycle.md` rules.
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

<!-- local-workflow-owner-policy-start -->
## Owner-selected routing policies

- Heavy is the default route for new sessions; an explicit route change lasts
  for the current session. Preserve the upstream Heavy fast path for standalone
  questions and small bounded tasks.
- Check the user-owned `~/.codex/codex_workflow/settings.json` before dispatch.
  `hydrogen_enabled: false` overrides Hydrogen-first policy: use the admitted
  native Terra route without requesting Hydrogen or inventing a failure receipt.
  Read/change the switch with `python runtime/orchestration.py --hydrogen status`,
  replacing `status` with `disabled` or `enabled` to set it; default is enabled.
- When enabled, eligible medium or high work attempts Hydrogen first and uses
  its real receipt and result to justify fallback. Terra High is the native
  fallback for a new admitted medium or high package without a Luna prerequisite;
  Luna repair still follows the role-specific checkpoint and ownership gates.
- Before every native named spawn, run the routing helper and use its returned
  stable agent_type. In settings, model_update_policy: latest_family selects the
  newest advertised numeric version in that role's family and synchronizes its
  existing profile/template before dispatch. Keep configured effort and role;
  never substitute Sol for Luna or Terra. Version examples and alias names are
  historical, not automatic-mode pins. Read runtime/model_family.md for exact
  runtime evidence and the current-parent rule; do not use shared model caches.
- model_update_policy: pinned disables catalog RPC and profile synchronization,
  preserving manual model/provider choices. Select pinned before an intentional
  LB rollback. An unset root director model follows native Codex's current
  default. Senior aliases retain canonical ownership, budget and closure.
- Treat Luna checkpoint hooks as a workflow-level guard, not platform-wide
  interception. Verify exact local journal identity and model; if a hook is
  unavailable, use the documented native review process. Do not infer live
  delivery or automatic escalation from installation or offline tests.
- Use `runtime/startup.py` for read-only repository startup evidence. Refresh
  only facts affected by a mutation or required by an acceptance gate.
<!-- local-workflow-owner-policy-end -->
<!-- codex-workflow-user-managed-end -->
