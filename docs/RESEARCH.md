# The research behind Fathom

## The topic

> **How often can one step be to blame? Limits and proofs for failure attribution in AI agents**

*Fathom* is the name of the tool. The line above is the name of the research. The tool is how the question gets measured.

**The question.** An AI agent works in many steps and fails at the end. Many papers and products try to name the step that caused it.
They assume that such a step exists, starting with the paper that founded the field. We ask:

1. How often can a failure be blamed on one step at all?
2. When it can, how do we *prove* which step it was, with few and cheap tests?
3. When it cannot, how do we say so honestly, instead of naming a wrong step?

**In two minutes, for a professor.** When a doctor asks which event made a patient ill, "none of them, it was likely from the start" is a
possible answer. For AI agents nobody checks for that answer. We found a simple way to do it. Take the failed runs and start each one over
from the beginning. The share that fails again, *R*, sets a limit: at most *(1 − R) / δ* of the failures can contain a step that raised
the chance of failing by *δ*. This is a theorem with a short proof, and the limit cannot be improved without more information. On our
unselected runs most failures simply repeat, so most of them have no guilty step. For the rest, Fathom runs the agent again
from chosen steps, finds the step with a statistical search, and proves it on fresh runs that the search has not seen.

## What is new, and what is not

| Part | State |
|---|---|
| The limit *(1 − R) / δ* on failures with a guilty step, and the identity behind it ("blame is variance") | **New, as far as we know.** We searched many times and did not find it stated anywhere. A specialist should still check this |
| A survey that measures which *kind* of step is to blame, with valid error bars | New combination of known statistics |
| A search over replays that may answer "no single step", followed by a proof on fresh replays | New combination. Replaying from a step and bisecting are known |
| Replaying an agent from a step, LLM judges, regression tests from recorded failures | Known, done by others below |

## The path

One step after the other. Each step needs the one before it.

| | Step | State |
|---|---|---|
| 1 | Build a debugger that can restart a recorded agent from any step without repeating real actions | Done |
| 2 | Compare its answers with an LLM judge and simpler searches, on 40 failures measured with 20 replays per step | Done |
| 3 | Ask when a guilty step can exist at all, and prove the limit | Done |
| 4 | Test the limit on failures that nobody picked by hand | Done, on three set-ups of one small model |
| 5 | Test it on data that other groups published | Done with pass rates of τ²-bench and with the numbers of two papers, marked ◆ below |
| 6 | Repeat step 4 with a model of twice the size, and compare with another tool that replays | Done. The larger model repeats its mistakes just as often: 90% against 89% |
| 7 | Repeat step 4 with large hosted models and a public benchmark | **Next.** Needs a paid model API or a larger graphics card |
| 8 | Have the proof and the claim of novelty checked by a specialist | Open. This is the best thing to ask a professor for |
| 9 | Finish [the paper](../paper/fathom.tex), then submit it to a workshop and to arXiv | Open. The draft exists |

## About "99% accuracy"

Fathom does not learn from data, so there is no training. Its settings were chosen on made-up runs and then tested on recorded ones, which
is the same idea as separate training and test data. "Accuracy" is three different numbers, and only the first two can be pushed to 99%:

- **When it says "proven", is it right?** Yes, 347 of 347 times on 150 failures that nobody picked. This number matters most, because people act on it.
- **When there is no guilty step, does it say so?** Yes, 100%.
- **When there is a guilty step, does it name it?** 98% on runs where every step was measured ten times, but
  only 9 such runs had a guilty step. On 11 more, measured four times, it is 72%, and there the right answer is itself uncertain. Better
  data has to settle this number. Until then, a claim of 99% here would not be true.

On the 40 runs with 20 replays per step, half of them with a planted mistake, the same three numbers are 99.7%, 100% and 99%.
We had looked at all of these runs while improving the search. The clean test is 42 failures of a larger model, collected afterwards: 100%, 100% and 92%,
the last one on only 3 runs with a guilty step.
All of them are in [benchmarks/results/accuracy.md](../benchmarks/results/accuracy.md).

## Papers

### Opened, and read where they matter to this work

| Paper | What we use it for |
|---|---|
| [Executable Prefix Values for Locating Agent Failures](https://arxiv.org/abs/2610.17633) | Closest to our search. Measures the whole curve of success chances. In long coding tasks failures often build up over several steps |
| [Counterfactual Ground Truth for Credit Assignment in Agent Trajectories](https://arxiv.org/abs/2612.35807) (CreditBench) | Finds no decisive step in 181 of 364 fully measured runs |
| [Structural Baselines Matter for Agent Failure Detection and Attribution](https://arxiv.org/abs/2610.16661) ◆ | A decisive step that replay can confirm exists in 11% of its τ-bench failures. The share differs widely between benchmarks |
| [Repair or Resample? Rethinking Failure Debugging in LLM Multi-Agent Systems](https://arxiv.org/abs/2608.25920) ◆ | Starting over repaired 6.9% of 536 failures within three attempts. So *R* is at least 93%, and by our limit at most 14% can have a step with an effect of one half |
| [Which Agent Causes Task Failures and When?](https://arxiv.org/abs/2505.00212) (Who&When) | The paper that started this field. It takes for granted that every failure has a decisive step, the earliest if there are several. The best method found 14% of them |
| [DoVer: Intervention-Driven Auto Debugging](https://arxiv.org/abs/2512.06749) | Notes that blaming a single step is often ill-posed, because several different changes can repair a run. Does not measure how often |
| [REFLECT: Intervention-Supported Error Attribution](https://arxiv.org/abs/2606.09071) | Tests a suspected step by replay and learns from the result |
| [ReplayRCA](https://arxiv.org/abs/2610.41025) | Scores a proposed repair against a placebo, so that luck is not counted as a repair |
| [A Survey for LLM Agent Trajectory Analysis](https://arxiv.org/abs/2612.05702) | Overview of 55 papers |
| [The Variance of Thought](https://arxiv.org/abs/2608.22467) | Closest mathematics. Limits how often one draw at one step changes the outcome. Never looks at failed runs only, which is what our limit is about |
| [How Much Can Repeated Running Buy?](https://arxiv.org/abs/2606.00920) | Splits the variance of benchmark scores into tasks and luck |
| [Disentangling Task Difficulty from Run-Level Failure](https://arxiv.org/abs/2610.05572) | In coding benchmarks only 22% to 41% of the tasks sometimes fail and sometimes succeed |
| [Causal Agent Replay: Counterfactual Attribution for LLM-Agent Failures](https://arxiv.org/abs/2606.08275) | Resamples each step with confidence intervals. We ran its published rule for a single step on our failures, see [the comparison](../benchmarks/results/real.md) |
| [Attributing Agent Failures to Their History Needs an Executed Counterfactual](https://arxiv.org/abs/2611.05650) | Argues that blame needs a real rerun, not an opinion |
| [ASSAY: Testing Harness Edits Where the Agent Fails](https://arxiv.org/abs/2612.17171) | Tests changes to an agent on paired continuations |
| [Who&When Pro: Can LLMs Really Attribute Failures in AI Agents?](https://arxiv.org/abs/2607.09996) | The best LLM judge finds the step in 74% of text runs, and in only half of the long ones |
| [Root-Cause Attribution Is a Search Problem](https://arxiv.org/abs/2609.13463) | Search over a long trace improves a judge |
| [ProbeAgent: Principled Diagnosis of Agent Failures in Verifiable Environments](https://arxiv.org/abs/2611.26897) | Diagnosis by probing the environment |
| [Replay Fidelity in LLM Agent Evaluation](https://arxiv.org/abs/2611.11216) | Shows what makes a replay differ from its recording |
| [CausalLoss-Fin: Attributing Financial-Agent Loss to Decisions and Infrastructure Faults](https://arxiv.org/abs/2609.25960) | Methods that only look at the agent also blame it for faults of the infrastructure |
| [No Task Fails Every Time](https://arxiv.org/abs/2608.15286) | One run per task hides rare damage. Its tasks were built to be uncertain, so it does not contradict our limit |
| [Chronicle: Cut-Point Replay for Regression Testing of LLM Agents](https://arxiv.org/abs/2609.20625) | Turns recorded incidents into tests |
| [BRIAR: Martingale Belief Smoothing on Bifurcation-Guided Reasoning Trees](https://arxiv.org/abs/2611.34746) | Uses the same mathematics (martingales) to train models |
| [A⁴: Tree-Based Adaptive Action Anticipation and Allocation](https://arxiv.org/abs/2612.40763) | Splits the variance of the outcome over the steps |
| [The Blown Lead Paradox](https://arxiv.org/abs/2601.18774) | How win probabilities move in games that end in a loss |
| [τ-bench](https://arxiv.org/abs/2406.12045) | The benchmark whose successor gives us published pass rates |
| [Improve Mathematical Reasoning in Language Models by Automated Process Supervision](https://arxiv.org/abs/2406.06592) (OmegaPRM) | Binary search for the first wrong step in reasoning |

### Known from the abstract only

These still have to be read before the paper is submitted.

[Repairs for Whom?](https://arxiv.org/abs/2610.38610) ·
[Learning from the Irrecoverable](https://arxiv.org/abs/2602.09598) ·
[Thought Anchors](https://arxiv.org/abs/2506.19143) ·
[Probabilistic Bisection](https://arxiv.org/abs/1612.03964) ·
[Noisy Binary Searching](https://arxiv.org/abs/2107.05753) ·
[Skill or Luck?](https://arxiv.org/abs/2402.12874) ·
[Confident and Wrong](https://arxiv.org/abs/2603.25764) ·
[Failure is a Process](https://arxiv.org/abs/2607.09510) ·
[AgentStepper](https://arxiv.org/abs/2602.06593) ·
[Safe Testing](https://arxiv.org/abs/1906.07801) ·
[AgentRx](https://arxiv.org/abs/2602.02475) ·
[SIRCA](https://arxiv.org/abs/2611.38588) ·
[EDGE](https://arxiv.org/abs/2609.01360) ·
[Causal Attribution for Agentic Decisions](https://arxiv.org/abs/2609.06445) ·
[Which Repairs Would Have Failed?](https://arxiv.org/abs/2612.41014)
