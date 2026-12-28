## Unselected runs of a real model

0 of 220 runs not restored exactly. 95% intervals over tasks.

| | quick_game | thinking_game | refund_desk | all together |
|---|---|---|---|---|
| Runs, one per task | 120 | 60 | 40 | 220 |
| Failed | 84 | 41 | 25 | 150 |
| Failure rate, counted | 70% (61%–78%) | 68% (55%–80%) | 62% (48%–78%) | 68% (62%–75%) |
| Failure rate, foretold by replays from the start | 71% (64%–78%) | 70% (60%–80%) | 57% (44%–70%) | 68% (63%–74%) |
| R: a failed run, started over, fails again | 90% (86%–95%) | 93% (88%–98%) | 85% (74%–94%) | 90% (87%–93%) |
| R from all tasks, E[p²]/E[p] | 90% (86%–93%) | 92% (87%–96%) | 84% (74%–92%) | 90% (87%–92%) |
| Total blame of all steps, 1 − R | 10% (5%–14%) | 7% (2%–12%) | 15% (6%–26%) | 10% (7%–13%) |
| Total squared effect over all runs / failure rate | 11% (6%–16%) | 8% (2%–18%) | 5% (-2%–14%) | 9% (6%–13%) |
| Law: failures with a decisive step, at most | 19% (11%–29%) | 13% (4%–24%) | 30% (12%–52%) | 19% (13%–27%) |
| Measured: failures with a decisive step | 11% (4%–18%) | 7% (0%–16%) | 32% (14%–52%) | 13% (8%–19%) |

## Which kind of step is to blame

| Agent | Step | Failed runs with it | Blame, all replays | Blame, one survey | p |
|---|---|---|---|---|---|
| quick_game | decide (first) | 84 of 84 | 5.5% | 6% (-1%–12%) | 0.12 |
| quick_game | decide after combine | 84 of 84 | 4.2% | 4% (-1%–8%) | 0.12 |
| thinking_game | decide after combine | 41 of 41 | 5.5% | 5% (-3%–12%) | 0.5 |
| thinking_game | decide (first) | 41 of 41 | 1.2% | 2% (-4%–9%) | 0.5 |
| refund_desk | decide after get_order | 25 of 25 | 7.0% | 20% (2%–35%) | 0.22 |
| refund_desk | decide after note | 24 of 25 | 8.0% | 12% (-3%–25%) | 0.75 |
| refund_desk | decide (first) | 25 of 25 | 2.0% | 4% (-11%–18%) | 1 |
| refund_desk | decide after find_customer | 25 of 25 | 1.0% | 4% (-11%–18%) | 1 |
| refund_desk | decide after calculate | 19 of 25 | 0.0% | 0% (-7%–7%) | 1 |
| refund_desk | decide after get_policy | 25 of 25 | 1.0% | -8% (-23%–9%) | 1 |
| refund_desk | decide after list_orders | 25 of 25 | -4.0% | -16% (-33%–4%) | 1 |

On made-up agents with 40 failed runs each, a survey's 95% intervals held the truth 96.0% of the time, a step that never matters was named 0.3% of the time, and the sure limit was too low 2.5% of the time.

## Searching the failed ones for a decisive step

| Method | Decisive step found (n=20) | Says "no single step" when there is none (n=113) | Replays |
|---|---|---|---|
| binary search, any success of 8 | 75% | 0% | 14 |
| test every step, 8 replays, may say none | 76% | 100% | 34 |
| screen, bisect, confirm | 79% | 99% | 25 |
| Fathom, expecting a guilty step (0.9) | 88% | 99% | 24 |
| Fathom, knowing nothing (0.5) | 78% | 100% | 21 |
| Fathom, starting from the law | 77% | 100% | 15 |

## The same tasks with a larger model

0 of 53 runs of the larger model not restored exactly.

| | quick_game, Qwen3-4B | quick_game, Qwen3-8B |
|---|---|---|
| Runs, one per task | 53 | 53 |
| Failed | 37 | 42 |
| Failure rate, counted | 70% (57%–83%) | 79% (68%–91%) |
| Failure rate, foretold by replays from the start | 70% (59%–81%) | 74% (64%–84%) |
| R: a failed run, started over, fails again | 89% (82%–95%) | 90% (85%–95%) |
| R from all tasks, E[p²]/E[p] | 88% (82%–93%) | 90% (85%–94%) |
| Total blame of all steps, 1 − R | 11% (5%–18%) | 10% (5%–16%) |
| Total squared effect over all runs / failure rate | 10% (5%–16%) | 4% (2%–7%) |
| Law: failures with a decisive step, at most | 22% (10%–36%) | 20% (10%–31%) |
| Measured: failures with a decisive step | 16% (5%–30%) | 7% (0%–16%) |

## Published results of agents on frontier models (tau2-bench)

Source: https://github.com/sierra-research/tau2-bench, web/leaderboard/public/submissions, MIT licence, commit 9daa383.

| Domain | Agent | Succeeds | A failed run fails again | Failures with a decisive step, at most |
|---|---|---|---|---|
| airline | Claude Opus 4.5 | 84% | 60% | 79% |
| airline | GPT-5.2 | 83% | 73% | 55% |
| airline | Gemini 3 Flash | 82% | 65% | 71% |
| airline | GLM-5 | 82% | 63% | 74% |
| airline | Qwen3.5-397B-A17B | 82% | 68% | 63% |
| airline | Gemini 3 Pro | 80% | 70% | 60% |
| airline | Claude Sonnet 4.5 | 72% | 64% | 71% |
| airline | Qwen3-Max-Thinking | 69% | 88% | 24% |
| airline | Claude-3.7-Sonnet | 64% | 85% | 30% |
| airline | GPT-5 | 62% | 81% | 38% |
| airline | Qwen3-Max | 60% | 89% | 22% |
| airline | GPT-4.1 | 56% | 81% | 37% |
| airline | GPT-5.2 | 52% | 65% | 71% |
| airline | o4-mini | 52% | 84% | 33% |
| airline | GPT-4.1-mini | 49% | 81% | 38% |
| banking_knowledge | Qwen 3.8 Max | 55% | 78% | 44% |
| banking_knowledge | Claude Opus 5 | 49% | 81% | 37% |
| banking_knowledge | Grok 4.5 | 48% | 84% | 32% |
| banking_knowledge | GPT-5.6-sol | 47% | 82% | 36% |
| banking_knowledge | GPT-5.5 | 45% | 87% | 25% |
| banking_knowledge | Muse Spark 1.1 | 40% | 82% | 37% |
| banking_knowledge | Claude Opus 4.7 | 40% | 85% | 30% |
| banking_knowledge | Claude Fable 5 | 40% | 89% | 23% |
| banking_knowledge | Claude Opus 4.8 | 40% | 86% | 28% |
| banking_knowledge | GPT-5.4 | 39% | 84% | 33% |
| banking_knowledge | GLM-5.2 | 37% | 81% | 38% |
| banking_knowledge | Kimi K3 | 37% | 81% | 38% |
| banking_knowledge | GPT-5.2 | 32% | 88% | 25% |
| banking_knowledge | Distyl ButtonAgent | 31% | 86% | 28% |
| banking_knowledge | Claude Opus 4.6 | 27% | 88% | 24% |
| banking_knowledge | Gemini 3 Flash | 27% | 84% | 33% |
| banking_knowledge | Gemini 3.1 Pro Preview | 26% | 85% | 29% |
| banking_knowledge | Claude Sonnet 4.5 | 25% | 87% | 25% |
| banking_knowledge | Inkling | 25% | 89% | 22% |
| banking_knowledge | Claude Opus 4.5 | 25% | 90% | 20% |
| banking_knowledge | Gemini 3 Pro | 18% | 89% | 21% |
| banking_knowledge | Grok 4.2 | 18% | 93% | 14% |
| banking_knowledge | Grok 4 fast | 16% | 91% | 17% |
| banking_knowledge | Gemini 2.5 Pro | 14% | 91% | 18% |
| banking_knowledge | Grok 4.1 fast | 13% | 94% | 12% |
| banking_knowledge | GPT-5.2 | 13% | 94% | 12% |
| banking_knowledge | GLM-5 | 10% | 97% | 6% |
| banking_knowledge | Qwen3.5-397B-A17B | 10% | 96% | 8% |
| retail | Qwen3.5-397B-A17B | 84% | 36% | 100% |
| retail | RAFT-30B-A3B | 82% | 46% | 100% |
| retail | GPT-5.2 | 82% | 35% | 100% |
| retail | GPT-5 | 82% | 47% | 100% |
| retail | Claude Opus 4.5 | 80% | 40% | 100% |
| retail | Qwen3-Max-Thinking | 79% | 52% | 96% |
| retail | Gemini 3 Flash | 77% | 54% | 93% |
| retail | Gemini 3 Pro | 76% | 48% | 100% |
| retail | GPT-5.2 | 75% | 49% | 100% |
| retail | GPT-4.1 | 74% | 62% | 75% |
| retail | GLM-5 | 74% | 49% | 100% |
| retail | Claude Sonnet 4.5 | 72% | 46% | 100% |
| retail | Qwen3-Max | 72% | 83% | 34% |
| retail | Claude-3.7-Sonnet | 72% | 81% | 38% |
| retail | o4-mini | 68% | 70% | 61% |
| retail | GPT-4.1-mini | 61% | 70% | 60% |
| telecom | Qwen3-Max-Thinking | 98% | 8% | 100% |
| telecom | Qwen3.5-397B-A17B | 98% | 6% | 100% |
| telecom | GPT-5 | 96% | 7% | 100% |
| telecom | Claude Opus 4.5 | 92% | 19% | 100% |
| telecom | Gemini 3 Flash | 91% | 12% | 100% |
| telecom | Gemini 3 Pro | 91% | 28% | 100% |
| telecom | GPT-5.2 | 90% | 30% | 100% |
| telecom | GLM-5 | 87% | 20% | 100% |
| telecom | Claude Sonnet 4.5 | 85% | 38% | 100% |
| telecom | Qwen3-Max | 84% | 58% | 84% |
| telecom | GPT-5.2 | 57% | 66% | 67% |
| telecom | o4-mini | 50% | 84% | 33% |
| telecom | Claude-3.7-Sonnet | 49% | 90% | 21% |
| telecom | GPT-4.1-mini | 49% | 80% | 40% |
| telecom | GPT-4.1 | 34% | 90% | 19% |
