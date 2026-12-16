# Workflow before/after: check reuse and aggregate usage

**No verified matching pair of real deployments was available.** A profile
captured during rollout cannot be the post-change observation. No chats or
model calls are needed for this benchmark. The CLI results below measure work
and elapsed time on a fixture, not token, billing, or subscription savings.

## Reproduce the CLI experiment

Use Python 3.11+ and a clone containing both **trusted** commits. This executes
their Python code, not the current working tree or installed runtime. The
harness does not fetch missing commits. It extracts the two packages into a
temporary directory in this checkout, uses isolated disposable Git projects,
and passes the reporter an explicit directory of generated records.

~~~sh
python -B scripts/benchmark_workflow_test.py -v
git rev-parse 2c6f1ce17f68673b60b3cdbed5b663018c807882^1
python -B scripts/benchmark_workflow.py synthetic --runs 3
python -B scripts/benchmark_workflow.py synthetic --runs 3 --before e7e2cfe2962a4b95e64014b2ff3a333d2b8ec6fb
~~~

Default pins: **224d5e0de797c6b0c85adc9778e87e6427eb66a6** (first parent
of PR #15) and **b1dfae27ec1c290817f5f249f128039c136cec34** (PR #22).
The second synthetic run isolates PR #22 from its first parent, **e7e2cfe**.
Use explicit full local commit IDs for both --before and --after to repeat
on another compatible pair.

Both arms validate the same copy of the after package via workflow.py.
The six requests are: valid cold start, repeat success, invalidate VERSION,
repeat failure, restore VERSION, and require a fresh pass. The harness
verifies exit codes 0/0/1/1/0/0 and the actual version or failure reason.
When supported, it checks that exactly the two repeats reuse the prior
outcome, counts logs for actual executions, and verifies that the gate
blocks after failure and passes after fresh success.

- **Direct**: no evidence helper. Invoke validate for each request. This is
  a specified no-cache baseline, not a claim that earlier agents always reran checks.
- **Inspect**: run cold and mandatory fresh directly through the helper;
  inspect every other request, then run only when needed.
- **Ensure**: one ensure request per step, including --fresh-required on the last.

## Results, 2026-12-16

Windows, Python 3.11.9, Git 2.55.0.windows.2. Three trials per arm with
alternating order, each starting without any evidence. Median elapsed
milliseconds; cold means **empty evidence**, not empty OS caches. Each
median is calculated independently. Request time includes process startup,
inspection, validation or reuse, and reading the result. It excludes fixture
setup, edits, and the two separately measured gates. Request CLI calls count
top-level launches, **not** child processes, Git commands, or model turns.

| Pair and strategy | Request CLI calls | Validations run | Cold | Repeat pass | Repeat failure | Six requests | With gates |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full, direct | 6 | 6 | 153 | 143 | 136 | 875 | n/a |
| Full, ensure | 6 | 4 | 754 | 353 | 350 | 3,951 | 4,423 |
| PR #22 only, inspect | 8 | 4 | 593 | 346 | 345 | 3,760 | 4,229 |
| PR #22 only, ensure | 6 | 4 | 745 | 345 | 342 | 3,871 | 4,329 |

All trials passed the acceptance checks. Reuse avoided two validator launches
versus the direct baseline. The evidence overhead outweighed that saving on
this small check. Against inspect, ensure saved two top-level CLI calls, not
two more validations. This experiment showed **no wall-time improvement**.
Do not extrapolate these timings to longer suites, real deployments, or other hosts.

### Separate reporter control

A generated director event (100 input) is copied to both a worker (30 own)
and an archivist (20 own). The plain JSON table reported 350 for all three
pins. The standalone --profile mode was absent before #15; both later pins
correctly reported 150 own and 350 raw. This tests the counting method, not
a change in underlying usage. It does not test the separate --profile-output
closure path. Never compare a legacy raw total with a later own total.

## Optional comparison of approved aggregate profiles

~~~sh
python -B scripts/benchmark_workflow.py profile rollout.json
python -B scripts/benchmark_workflow.py compare before.json after.json
~~~

Only pass aggregate profile JSON, never session journals. Keep copies private.
The single-profile command emits numerical aggregates only. Its observed
duration ends at the last measured event, not necessarily at task acceptance.
For comparison, add a top-level **benchmark** object to each approved private
copy using verified metadata, not guesses. Example using fictitious labels:

~~~json
{
  "benchmark": {
    "phase": "before",
    "revision": "224d5e0de797c6b0c85adc9778e87e6427eb66a6",
    "wall_seconds": 120,
    "match": {
      "task": "fixture-v1-at-input-revision",
      "prompt": "prompt-v1",
      "tools": "toolset-v1",
      "platform": "test-host-v1",
      "provider": "example",
      "route": "heavy",
      "reporter": "same-profiler-revision-and-window-policy",
      "roles": {
        "main agent": {"model": "director-model", "effort": "high"},
        "tester": {"model": "worker-model", "effort": "low"},
        "archivist": {"model": "archive-model", "effort": "low"}
      },
      "checks": {"valid-package": true, "reject-bad-version": true}
    }
  }
}
~~~

Use phase after and its actual revision on the second copy. Supply the full
role set from each profile. If model/effort varied within a role, do not use
a single label. Use the same input revision, task, prompt, tooling, host,
acceptance checks and profiler in both arms. Measure wall_seconds independently
from deployment start through acceptance, covering the whole reporting window.
Never add agent durations together. Only approved metadata may substantiate
these labels; this tool checks consistency, **not** operator attestations.

The comparison requires ordered, non-overlapping profiles, distinct workflow
revisions, passing checks, complete matching labels, no profile warnings or
ambiguous replay/reset counts, and usage in all three scopes. It reports
after minus before. Director means main agent, archivist is separate, and
all other roles are workers. Input is own input including cache; net input is
own input minus own cached input. Output is separate. Neither net nor total
input is a subscription meter. No session IDs, task text or warning text are
included in the result.
