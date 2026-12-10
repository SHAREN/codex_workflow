# Project Diary

## 2026-12-10 — Explicit provider choice

- Keep the Hydrogen switch user-owned and separate from shipped defaults.
  Disabling the provider is a user choice, not an outage or failed attempt.
- The Codex Threads observer used an older runtime than Desktop. Their shared
  model cache could not prove model availability in the runtime launching a
  worker. Verify the actual runtime's advertised catalog; do not infer a model
  downgrade from a different runtime's cache.
- The active auxiliary Hydrogen adapter now defaults to no task deadline.
  The outer MCP transport allows 24 hours; connection and file-operation
  deadlines remain independent. This adapter is maintained separately.


## Decisions and Lessons

- On case-insensitive Windows, the installer treated the tracked
  `codex_workflow/` source directory as extracted `Codex_Workflow` staging.
  The tracked source was restored from the pinned base. Verify that install
  plans identify the staging directory by its actual name before applying
  any cleanup to a source checkout.
- Keep the hourly supervisor's authority in its dedicated Codex thread.
  Treat the original working thread as an event source. The original parent
  remains responsible for releasing the worker and accepting any escalation
  that changes project work.
- A completed heartbeat is insufficient evidence of monitoring. The first
  timed turn returned a notification decision before scanning. After the
  owner-authorized service instruction, the timed run performed the scan,
  obtained a real reviewer result, and acknowledged the batch.
