40 failed runs, 0 not restored exactly

| Method | Planted step found (n=20) | Decisive step found (n=18) | Says "no single step" when there is none (n=17) | Effect of blamed step (n=40) | Replays | Model calls |
|---|---|---|---|---|---|---|
| first step | 0% (0%–0%) | 0% (0%–0%) | 0% (0%–0%) | 0.00 (-0.03–0.03) | 0 | 0 |
| last step | 0% (0%–0%) | 0% (0%–0%) | 0% (0%–0%) | 0.00 (0.00–0.00) | 0 | 0 |
| random step | 12% (10%–13%) | 12% (11%–14%) | 0% (0%–0%) | 0.06 (0.04–0.07) | 0 | 0 |
| LLM judge | 45% (25%–65%) | 33% (11%–56%) | 0% (0%–0%) | 0.20 (0.10–0.31) | 0 | 0 |
| binary search, any success of 8 | 82% (65%–97%) | 95% (84%–100%) | 0% (0%–0%) | 0.45 (0.32–0.59) | 24 | 112 |
| binary search, half of 8 | 81% (65%–95%) | 96% (92%–100%) | 0% (0%–0%) | 0.43 (0.29–0.57) | 23 | 119 |
| test every step, 8 replays | 86% (73%–96%) | 93% (85%–100%) | 0% (0%–0%) | 0.46 (0.33–0.60) | 70 | 311 |
| test every step, 8 replays, may say none | 84% (70%–95%) | 94% (86%–100%) | 98% (96%–100%) | 0.42 (0.29–0.57) | 70 | 310 |
| screen, bisect, confirm | 85% (70%–96%) | 97% (92%–100%) | 97% (93%–100%) | 0.44 (0.31–0.58) | 67 | 304 |
| Fathom | 81% (63%–95%) | 94% (84%–100%) | 89% (78%–99%) | 0.44 (0.31–0.58) | 35 | 131 |
| Fathom with judge hints | 84% (69%–97%) | 94% (85%–100%) | 90% (79%–99%) | 0.45 (0.31–0.59) | 34 | 122 |

Fathom: a proof in 49% of searches, for a step without effect in 0.0%

Fathom with judge hints: a proof in 50% of searches, for a step without effect in 0.0%
