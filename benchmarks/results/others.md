| Agent | Runs | Failed | Named a step | Proven | Proven steps that made a difference again | Said "no single step" | … and no big step showed up again | Replays per search |
|---|---|---|---|---|---|---|---|---|
| airline | 12 | 9 | 2 | 1 | 1 of 1 | 7 | 6 of 7 | 53 |
| text_to_sql | 5 | 2 | 1 | 1 | 1 of 1 | 1 | 1 of 1 | 78 |

"Made a difference again": on 10 + 10 replays that Fathom never saw, the run failed at least 20 points less often with the named step done
again. "No big step": on 10 new replays from every model call, the failure rate never rose by 50 points or more from one call to the next.

The tasks are ours. The first airline customers were too hard for this small model, which failed every time, so we made them easier before
Fathom saw a run. The text-to-SQL agent may take 8 steps here instead of 20.

This is a small test. More runs were planned, but it was stopped early because each search costs hundreds of model calls on a laptop. One more
database question was being searched at that moment and is not in the table.

## Rules suggested by the same model (`--fix`, airline agent)

| Run | Without the rule | With the rule | Proven to help |
|---|---|---|---|
| 1 | failed 20 of 24 times | 10 of 24 | yes |
| 2 | failed 25 of 25 times | 19 of 25 | no |

Run 0 succeeded this time, so there was nothing to fix. This test was stopped early as well.
