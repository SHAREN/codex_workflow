# Issue 10: instruction reuse baseline

## Observed baseline

A scoped, anonymized read of one local Executor journal counted file-read tool
inputs only. No transcript text, identifiers, or raw event records are included.

| Source | Full reads in initial turn | Same-file full rereads | Scoped section reads |
| --- | ---: | ---: | ---: |
| `watchdog.md` | 2 | 1 | 0 |
| `luna_checkpoint_guard.md` | 2 | 1 | 0 |
| Installed Heavy route | 1 | 0 | 0 |
| Repository Heavy route | 1 | 0 | 0 |
| Repository Medium route | 1 | 0 | 0 |
| Installed lifecycle guide | 1 | 0 | 0 |
| Repository lifecycle guide | 0 | 0 | 1 |

The two same-file rereads followed a multi-file tool result that was truncated;
they were recovery reads. The repository lifecycle read was limited to
`Worker Briefs` and came from a different path than the installed guide, so it
is listed as a section read rather than a duplicate full read. On the follow-up
turn, no unchanged instruction file was reopened; one newly requested issue 6
profile was read. That profile identifies its sample as synthetic and was not
used for the observed counts.

## Reproducible comparison

Synthetic illustration, not a measured result: for three unchanged guides, a
full reread on continuation changes the count from 3 to 6; reusing their
verified context keeps it at 3. If one guide changes, reread its affected
section. Apply a user correction immediately, and still run any required fresh
state or safety check.

To reproduce the baseline, count executed file-read commands, group full reads
by exact source path, and record section queries separately. Exclude prompts,
tool outputs, and path mentions inside scripts; retain aggregate counts only.
