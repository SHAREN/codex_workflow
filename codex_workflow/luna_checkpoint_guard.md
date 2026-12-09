# Luna checkpoint review and guard

The checkpoint guard supports the native parent/worker lifecycle. It reads the
exact local worker journal and counts unique response IDs for audited Explorer
and Default Executor turns. It does not export transcript content, launch a
model, start or resume a thread, or force-cancel an in-flight tool. Review state
and bounded evidence references remain local.

## Review points

- Explorer: review at 20 responses, then 30, 40, and every 20 after that.
- Default Executor: review at 25, 30, 40, 50, then every 25 after that.
- At Executor 30, escalation requires two distinct failed reasoning approaches.
  At 40 or later, one distinct failed approach is sufficient.
- At Explorer 30 or later, one distinct failed reasoning approach is sufficient.

A due checkpoint requests an evidence-based review; it does not by itself change
the worker. Continue with the same owner when there is concrete progress. A
build, network, permission, tooling, missing-input, or elapsed-time problem is
an external blocker, not a reasoning stall. For a confirmed stall, return the
exact handoff and release overlapping ownership before the main routes the
remaining package. Eligible reasoning escalation uses Hydrogen High first;
Terra High requires the real provider receipt/result or a concrete scope
restriction. Never claim live escalation based on offline tests or hook
registration.

## Hook identity and activation

Use the local journal as the source of worker identity, role, model, parent, and
turn. `PreToolUse` may omit advisory agent fields; when its transcript path and
turn identify one exact verified worker journal, the guard may use that journal
identity. `SubagentStop` may carry the parent session ID and agent transcript
path; use the exact child journal and its current started turn. A hook model
field is not a substitute for the worker turn's journaled model. Conflicting,
ambiguous, missing, or outside-root evidence must not broaden matching or
trigger an escalation.

The host may require explicit trust review for new hook definitions. Confirm
effective hook status and actual delivery with the supported host interface.
Until delivery is verified, use the documented native review command or
watchdog reconciliation. Registration and offline replay do not prove live
hook delivery or platform-wide interception of direct spawn calls.
