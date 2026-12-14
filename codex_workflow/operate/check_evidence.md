# Check result evidence

Use the portable runtime/check_evidence.py helper when another agent may need
to reuse a check result. It requires Python 3.11 or newer and Git, runs the
requested executable with an argument list (without a shell), and stores one
JSON record per run in the evidence directory.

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
