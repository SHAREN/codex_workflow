# Workflow efficiency study

## Context reuse after pauses

An aggregate review of 272 subsequent turns found that 41 followed a gap of at
least 30 minutes. Their first responses accounted for 2,342,709 of 2,559,857
uncached input tokens across the reviewed turns. The 20 turns after at least
60 minutes are included in those 41.

| Group | Turns | Uncached first-response input tokens |
| --- | ---: | ---: |
| All subsequent turns | 272 | 2,559,857 |
| Gap ≥ 30 minutes | 41 | 2,342,709 |
| Gap ≥ 60 minutes | 20 | 1,989,144 |

Measure each gap through the first response of the next turn. Sum uncached
input tokens on those first responses within each group. The gap includes
time spent waiting for that response. The association does not establish a
cache expiration time or show that the pause caused the token usage.

## Repeated checks

| Measure | Count |
| --- | ---: |
| Profiles reviewed | 9 |
| Repeated checks in the original count | 3,713 |
| Mandatory preflight repeats in that count | 2,829 |
| Ordinary repeats under the revised classification | 702 |

Classify repeated checks by purpose before comparing counts. Separate mandatory
preflight and other required gates from ordinary repeats. The revised ordinary
count uses a narrower classification and is not a measured reduction in
runtime or required checks.

## Synthetic follow-up design

Use synthetic inputs with a fixed set of checks and known completion states.
Compare cold and warm runs separately, keeping inputs and required gates
constant. Count catalog calls and check that both approaches return the same
decision. A limited reference experiment used three calls in one approach and
one in the other. Warm and cold timing observations are sensitive to setup
and cannot be generalized to public implementations.

Repeat with different synthetic states and report the run conditions and
variation. Verify required checks independently before claiming a benefit.
These observations describe a limited study and reference experiments. They
do not establish production performance or automatic enforcement.

### Reference timings

In a synthetic long-context fixture of about 13 MB, warm preflight median time
was 132.3 ms before and 98.9 ms after the reference change. A single cold
sample was 182.3 ms and 213.9 ms respectively. The short warm fixture measured
99.2 ms and 98.6 ms. Three separate catalog calls took 9.42 s, compared with
3.06 s for one shared call. These are limited reference observations, including
the cold regression. They do not measure a shipped local runtime or establish
production savings.
