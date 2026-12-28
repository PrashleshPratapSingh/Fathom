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
| Causal Agent Replay, K = 16 | 81% (63%–96%) | 94% (83%–100%) | 79% (62%–94%) | 0.45 (0.32–0.59) | 140 | 621 |
| Causal Agent Replay, K = 8 | 78% (60%–93%) | 93% (80%–100%) | 94% (87%–100%) | 0.43 (0.30–0.57) | 70 | 310 |
| Fathom | 80% (62%–94%) | 94% (84%–100%) | 99% (98%–100%) | 0.44 (0.30–0.58) | 29 | 133 |
| Fathom with judge hints | 82% (66%–96%) | 94% (85%–100%) | 99% (99%–100%) | 0.44 (0.31–0.58) | 29 | 127 |

Fathom: a proof in 49% of searches, for a step without effect in 0.0%

Fathom with judge hints: a proof in 49% of searches, for a step without effect in 0.0%
