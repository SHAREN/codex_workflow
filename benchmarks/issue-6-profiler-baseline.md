# Issue 6 profiler baseline

Generated locally with `report_tokens.py --profile` from a synthetic parent and two-worker journal. No real session logs or message contents were used. The five-second window contains one 100-token parent usage record, one own record for each worker (20 and 30 tokens), and one copied parent record in each worker journal. Each worker's own input remains 20 and 30 while the raw input total rises from 150 to 350.

The wait total is the overlap-aware union of the parent and worker wait intervals. Compaction is a point marker in this sample, so its duration is unavailable. The same command name and arguments use distinct call IDs for real invocations; the report counts those IDs and keeps inherited calls separate.

```text
# Local deployment profile

Observed duration: 5.000 seconds.
Input totals: 350 raw; 150 own; 200 inherited.
Input includes cached input; cached input is shown as a subset.
Wait intervals (overlap-aware union): 4.000 seconds.
Compaction duration: unavailable unless the journal contains paired interval records.

| Agent | Sessions | Own usage records | Inherited records | Raw input | Inherited input | Own input | Cached input | Own output | Tool calls | Inherited tool events | Repeat tool deliveries | Wait union (s) | Compactions | Counter resets |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| main agent | 1 | 1 | 0 | 100 | 0 | 100 | 0 | 1 | 2 | 0 | 0 | 3.000 | 1 | 0 |
| worker | 2 | 2 | 2 | 250 | 200 | 50 | 0 | 2 | 3 | 4 | 0 | 3.000 | 0 | 0 |

Limitations:
- main agent: compaction markers have no paired duration in the observed records

Local rollout metadata only; this is not billed usage or quota consumption.
```
