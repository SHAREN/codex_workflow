# Check result evidence

Use the portable runtime/check_evidence.py helper when another agent may need
to reuse a check result. It requires Python 3.11 or newer and Git, runs the
requested executable with an argument list (without a shell), and stores one
JSON record per run in the evidence directory.

## Default for repeatable checks

Use **ensure** with the exact command and current versions. It reuses matching
evidence or runs the supplied check when evidence is missing or stale. A reused
failure retains its nonzero exit code. The helper keeps a separate log for each
run in the evidence directory by default. Supply **--inputs-complete** only
after accounting for external inputs. Without it, a successful run cannot
pass acceptance. Declare ignored or external inputs with **--input** and relevant
versions with **--dependency**. Use **--fresh-required** for mandatory fresh
checks. Only use **ensure** for checks safe to repeat.

    python -B WORKFLOW_RUNTIME/check_evidence.py ensure --evidence-dir .task/check-evidence --check unit --root . --inputs-complete --tool-version python=3.13 -- python -m unittest discover -s tests

Replace the example version with the actual version. The JSON reports **reused**
or **ran**, with a record and log reference. A nonzero exit blocks acceptance.
If the executable cannot start, the helper returns 2 and records **start_failed**
with no process exit code. This attempt supersedes an older pass; fix the
launcher and run **ensure** again. If evidence storage itself fails, do not
rely on earlier records. **inspect** alone never creates an attempt.
Run the gate for all required checks after completing them.

For cleanup, use a separate check and a command that cleans only resources
owned by the task. If it returns the declared blocked code, **ensure** stops
without retrying it. Once the resource is available, explicitly retry only that
cleanup with the same command and blocked code. The retry requires a prior
blocked record and preserves earlier logs.
Evidence is bound to the canonical worktree. Retry also requires unchanged
recorded inputs. If the worktree or inputs changed, review the cleanup and
use an explicit **run** instead. Older records without worktree identity cannot
authorize a retry or be reused.

    python -B WORKFLOW_RUNTIME/check_evidence.py ensure --evidence-dir .task/check-evidence --check cleanup --cleanup-for unit --root . --inputs-complete --tool-version python=3.13 --blocked-exit-code 75 -- python cleanup_owned_profile.py
    python -B WORKFLOW_RUNTIME/check_evidence.py retry-cleanup --evidence-dir .task/check-evidence --check cleanup --cleanup-for unit --root . --inputs-complete --tool-version python=3.13 --blocked-exit-code 75 -- python cleanup_owned_profile.py
    python -B WORKFLOW_RUNTIME/check_evidence.py gate --evidence-dir .task/check-evidence --root . --check unit --check cleanup --require-cleanup cleanup=unit

For test-owned resources, pass **--cleanup-for TEST** on every cleanup
operation (including **inspect** and **retry-cleanup**). The cleanup input
includes the latest test record's name and digest from this worktree.
Reusing a test keeps that binding; a new attempt, even with identical inputs,
requires new cleanup. An old blocked retry cannot switch attempts. Review
ownership before an explicit **run** if the old cleanup is still blocked.

On **gate**, list both IDs with **--check** and require their relationship
with **--require-cleanup CLEANUP=TEST**. Repeat for separate cleanup IDs.
The gate always checks a recorded binding. Requiring it explicitly also
rejects an unbound or differently bound result. Independent checks and
older unbound records retain their original semantics without this option;
no relationship is inferred from names, timestamps or the blocked exit code.

Retry only after resolving the blocker. If the command changes, review the new
cleanup and use an explicit **run** for the new command. Recheck affected tests
with **ensure** if their inputs changed. The gate checks recorded input state;
use **ensure** with current declared tool and dependency versions before it.

## Individual operations

Run a check:

    python -B WORKFLOW_RUNTIME/check_evidence.py run --evidence-dir .task/check-evidence --check unit --root . --inputs-complete --tool-version python=3.13 --env PYTHONPATH --log .task/logs/unit.log -- python -m unittest discover -s scripts

WORKFLOW_RUNTIME is the installed workflow runtime directory. Replace the
example tool version and command with the actual check. Omit --log for a
short check whose complete output is already available. The command after
-- is passed as separate arguments; shell operators and shell expansion are
not used by the helper. Quote characters that your invoking shell would
otherwise expand.

Before an optional repeat, inspect the latest record with the same check name,
command, tool versions, dependencies, inputs, and environment declarations:

    python -B WORKFLOW_RUNTIME/check_evidence.py inspect --evidence-dir .task/check-evidence --check unit --root . --inputs-complete --tool-version python=3.13 --env PYTHONPATH -- python -m unittest discover -s scripts

inspect returns decision: reuse only when a stable result matches the current
inputs. Its response includes the record path, outcome, exit code, time,
duration, and log link. A run decision means to execute the check and keep the
new record. Add --fresh-required to inspect when a required gate must run
again; this always returns run. The helper never skips a required check or
launches it from inspect.

The record includes the Git revision, changed tracked and new non-ignored
files with content hashes, explicit inputs, the command, declared tool and
dependency versions, operating system and Python versions, declared
environment fingerprints, result, exit code, timestamps, duration, and an
optional log link. Use repeatable --input PATH for ignored files, files
outside the worktree, or other local inputs. Use --dependency NAME=VERSION
for dependencies that are not fully represented by repository files. Use
repeatable --env NAME only for relevant non-secret environment variables;
the helper records their fingerprints, not their values.

--inputs-complete is an explicit assertion that all inputs outside the Git
worktree have been declared. Without it, the result is recorded but cannot be
reused. If a check depends on a secret-bearing environment variable, declare
its name with --sensitive-env NAME; only presence is recorded and reuse is
disabled. Never pass a secret in the command line. The helper redacts common
secret flags and credential headers and also disables reuse when it detects
redaction.

The helper compares inputs before and after the command. If code, dependencies,
declared environment, or file metadata change while the check runs, the record
is marked unstable and cannot be reused. A passing command with unstable
inputs returns exit code 3. Check output is not copied into the JSON record;
keep any log in the task's approved scratch area, sanitize it before sharing,
and provide only the short summary and record/log links to the next agent.
Records support review and handoff; they do not replace independent acceptance
or mandatory fresh checks.

For repeatable checks, share the exact `ensure` argv and check ID with the
Executor, Tester and finish gate. Put the same argv in the finish test plan so
an unchanged passing check can be reused. Declare complete inputs and actual
versions only when verified. Run affected checks after changes and reserve
`--fresh-required` for mandatory fresh checks. Bind cleanup with
`--cleanup-for TEST` and require both checks with `gate` and
`--require-cleanup CLEANUP=TEST`. Preserve nonzero results and diagnostic links.

## Separate tests from cleanup

Record tests before cleaning temporary outputs. Keep the evidence directory and
logs outside any profile or scratch directory that cleanup may remove; the
evidence directory is excluded from the input fingerprint. For browser tests,
use a dedicated task-owned profile, close the Playwright context/browser
normally, and only close processes started by that test. Never stop another
process to release a profile.

Run tests and cleanup as separate checks:

    python -B WORKFLOW_RUNTIME/check_evidence.py run --evidence-dir .task/check-evidence --check browser-tests --root . --inputs-complete --tool-version python=3.13 --log .task/check-evidence/browser-tests.log -- python -m unittest discover -s tests
    python -B WORKFLOW_RUNTIME/check_evidence.py run --evidence-dir .task/check-evidence --check browser-cleanup --cleanup-for browser-tests --root . --inputs-complete --tool-version python=3.13 --blocked-exit-code 75 --log .task/check-evidence/browser-cleanup.log -- python cleanup_owned_profile.py
    python -B WORKFLOW_RUNTIME/check_evidence.py gate --evidence-dir .task/check-evidence --root . --check browser-tests --check browser-cleanup --require-cleanup browser-cleanup=browser-tests

The cleanup command must return 0 after cleanup, and may use the declared
**--blocked-exit-code** when an owned temporary file is still in use. Its exact
diagnostic stays in the cleanup log and its record is marked **blocked**.
**gate** returns 4 with status **blocked** until every required check has a
current, stable, complete passing record. It only reads evidence; it does not
delete files or terminate processes.

When resuming, inspect each result with the same inputs and command (including
the same **--blocked-exit-code** for cleanup). If the test result returns
**reuse**, keep it. A blocked cleanup result always returns **run** from
**inspect**, so retry cleanup without rerunning current tests. If inputs
changed, rerun the affected check. Use **--fresh-required** for any mandatory
fresh check even when its prior record matches. Run **gate** again after
cleanup; changed code or incomplete/stale evidence keeps overall acceptance
blocked.

## First-run check diagnostics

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
