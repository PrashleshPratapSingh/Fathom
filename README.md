<div align="center">

# Fathom

**Find the step that made your AI agent fail, with proof instead of a guess.**

[![CI](https://github.com/PrashleshPratapSingh/Fathom/actions/workflows/ci.yml/badge.svg)](https://github.com/PrashleshPratapSingh/Fathom/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[What it is](#what-is-fathom) · [Quick start](#quick-start) · [Your own agent](#use-it-on-your-own-agent) · [How it works](#how-it-works) · [Results](#results) · [Limits](#limits) · [The research](docs/RESEARCH.md)

</div>

### Project contributors

[Prashlesh Pratap Singh](https://github.com/PrashleshPratapSingh/Fathom/commit/24cbff5f93fcec57a406af1a7d4336a6427921fd) built the database schema, trace ingestion API and Python SDK. Each recorded span points to its parent, so a developer can follow a nested call back through a run. [Abhishek Tiwari](https://github.com/PrashleshPratapSingh/Fathom/pull/2) contributed the evaluation engine, test agent and regression exporter. See also [Abhishek’s repository](https://github.com/abhishektiwari8626-ctrl/Fathom).

![A failed run drawn as a voyage of 11 steps. Started again at step 5, 19 of 20 replays come home. Started at step 6, all 20 sink. So step 5 decided the failure](docs/voyage.gif)

*A real run of an agent with 11 steps, with a mistake that we slipped into step 5. Each small ship is one real replay. Open
`site/index.html` to steer the ship yourself, and to watch the search work on three recorded failures.
[Watch the whole idea in one minute](docs/fathom.mp4).*

```bash
pip install git+https://github.com/PrashleshPratapSingh/Fathom
fathom demo        # an agent fails and Fathom finds the step: a few seconds, no API key, no server
```

## What is Fathom

An AI agent works in many steps: it reads a request, calls a model, uses tools, and acts. When the final result is wrong, the
step that shows the problem is often not the step that caused it. A booking fails at step 6 because the model picked a full hotel at step 4.

Tracing tools show you all the steps and leave the guessing to you, or ask a second LLM for its opinion. Fathom is a
debugger that **runs your agent again** from different steps and measures how the outcome changes. It then tells you:

- **which step decided the failure**, with the numbers behind it,
- **or that no single step did**, so you should change the prompt or the code instead,
- **and whether your fix really works**, tested the same way.

### What you can use it for

| You have | Fathom gives you |
|---|---|
| Many failed runs, and no idea where to start | `survey_failures`: whether single steps can be to blame at all, and which kind of step is |
| One failed run that nobody understands | `find_cause`: the step that decided it, tested on fresh replays |
| Several steps that each did a part of the damage | `share_blame`: how much each of them contributed |
| A guilty step, and no idea how to repair it | `suggest_fix`: a model proposes rules for the prompt, and only one that replays prove is kept |
| A new prompt, model or code change that "looks better" | `prove_fix`: failure rates with and without the change, and whether the gap could be luck |
| A bug that must not come back | `fathom check`: a GitHub check that stops a pull request if the agent became worse |
| A question like "what if step 3 had got other input?" | A web UI where you edit a step's input and rewind the run from there |

It is a library for Python, with [one for JavaScript and TypeScript](js/README.md), and a web UI. You can use the library alone, without a server.
Everything runs on your own machine.

## Quick start

`fathom demo` needs only Python 3.10 or newer. For the web UI you also need Docker. No API key: the demo agent uses a stand-in for the model.

```bash
git clone https://github.com/PrashleshPratapSingh/Fathom.git
cd Fathom
docker compose up --build --wait        # API and web UI on http://localhost:8000
pip install -e .
python -m agents.trip_planner --serve   # a small agent that sometimes books a full hotel
```

![The web UI of Fathom: a chart of the failed run, the step that decided it, and the replays that prove it](docs/screenshot.png)

Open the link it prints. You see the failed run, the step that decided it, and the replays that prove it. Click another step on the
chart to see how the replays from there ended. Choose a step, press
**Edit and rewind**, and the agent on your machine really runs again with your input. Rewinding works for as long as the demo
keeps running; after that the runs can still be read.

## Use it on your own agent

Mark the steps you want to tell apart with `@fathom_trace`, and say in code what counts as a failure. This example is
complete and needs no server:

```python
import random
from fathom_sdk import FathomClient, fathom_trace, find_cause, record

client = FathomClient(enabled=False)  # use FathomClient() to see your runs in the web UI

@fathom_trace(client=client, kind="llm_call")
def pick_tool(question):
    return random.choice(["calculator", "search"])  # your model call goes here

@fathom_trace(client=client, kind="tool_call", side_effects="read")
def use_tool(tool, question):
    return "42" if tool == "calculator" else "nothing found"

@fathom_trace(client=client, kind="llm_call")
def write_answer(result):
    return f"The answer is {result}."

def agent(question):
    return write_answer(use_tool(pick_tool(question), question))

def failed(run):
    return run.result != "The answer is 42."

recording = record(agent, "What is 6 times 7?")
while not failed(recording):  # it fails about half the time; keep a failed run
    recording = record(agent, "What is 6 times 7?")

print(find_cause(recording, failed).explanation)
```

It prints something like this:

```text
Doing 'pick_tool' (steps[0]) again, the run failed 2 of 6 times. Keeping it and redoing only what
follows, it failed 6 of 6 times. So this step decided the failure.
```

**Know the price first.** `print(estimate_cost(recording))` tells you before a single replay is run, for the example above:

```text
Usually 9 to 15 replays, at most 100. That is 13 to 20 model calls, and never more than 198.
```

If the recorded answers say how many tokens they used, it counts tokens as well, and `.price(per_million_tokens)` turns them into money.

If redoing that step still leaves many failures, Fathom says that an earlier step may matter too. Pass `steps=range(0, k)` to look
for it among the steps before *k*. Pass `confidence=0.99, budget=200` to
get a proof more often, for about twice the replays.

Async agents work the same way with `record_async`, `find_cause_async` and `prove_fix_async`. Pass `parallel=8` to any of these
functions to run several replays at once.

### Which agents does it work on?

Any agent written in Python, JavaScript or TypeScript that can run again, if code can tell a good result from a bad one. It does not
matter which model it uses. Agents built with a common framework need [one line](#connect-a-framework-with-one-line). In other agents you
mark each step yourself.

To check this, we wrote five small agents after Fathom was finished and hid a mistake in each, with a stand-in for the model. In three the
mistake was in one step, in two it was in the prompt or the code. Fathom gave the right answer in 500 of 500 searches
([table](benchmarks/results/unseen.md)). With four agents built with LangChain and LangGraph it was 399 of 400
([table](benchmarks/results/frameworks.md)). These are simple cases. The harder tests with a real model are under [Results](#results).

### Connect a framework with one line

```python
from fathom_sdk.langchain import trace_langchain

trace_langchain(client=client, tools={"search_hotels": "read", "book_hotel": "write"})
```

| Your agent is built with | Import | Tested with |
|---|---|---|
| LangChain, LangGraph | `from fathom_sdk.langchain import trace_langchain` | 1.0, 1.4, 1.7 |
| OpenAI Agents SDK | `from fathom_sdk.openai_agents import trace_openai_agents` | 0.30 |
| CrewAI | `from fathom_sdk.crewai import trace_crewai` | 1.15 |
| smolagents | `from fathom_sdk.smolagents import trace_smolagents` | 1.26 |
| Vercel AI SDK | `traceModel` and `traceTools`, see [js/README.md](js/README.md) | 6 |

Now every call of a model or a tool is a step, in the whole program. You do not change the agent:

```python
def travel_agent(question):
    state = agent.invoke({"messages": [{"role": "user", "content": question}]})
    return state["messages"][-1].content

recording = record(travel_agent, "Book me a room in Paris")
```

- **Say what each tool does.** `"read"` tools run again in a replay, `"write"` tools never do. A tool you leave out counts as unknown
  and is held back like a write, so forgetting one cannot book a second room.
- **Agents with a memory.** Create the memory inside the function that you record. With a LangGraph checkpointer, use a new
  `thread_id` in each run. Otherwise a replay remembers the run before.
- **Not covered:** code that reaches the outside world without a model, a tool or a retriever. Mark it with `@fathom_trace`.

### Trace OpenAI or Anthropic calls with one line

```python
from openai import OpenAI
from fathom_sdk import trace_model

llm = trace_model(OpenAI(), client=client)  # every call through llm is now a step, streamed ones too
```

This covers the model calls. Tools still need `@fathom_trace`, above all those that write.

### Look at runs you already have

```bash
fathom import trace.json                 # OpenTelemetry (OTLP/JSON) or an export from Langfuse
fathom import --langfuse <trace id>      # straight from Langfuse, with its usual LANGFUSE_... variables
```

The runs then appear in the web UI, with their model and tool calls as steps. A log cannot be replayed, because it holds no agent. To find
the step that decided a failure, record the agent itself.

### Start with a survey when you have many failures

```python
from fathom_sdk import survey_failures

survey = survey_failures(recordings, failed, parallel=8)  # failed runs as they came, not hand-picked
print(survey.explanation)
```

```text
Started over, 27 of 30 failed runs failed again. So a single step decided at most 48% of these failures. For the
others, look at the agent's prompt, model or tools rather than for a bad step.
```

If every task has its own right answer, look it up by the agent's arguments: `run.args` and `run.kwargs` are there in recordings
and replays. A survey costs one replay per model call of each run. With `steps=False` it is a single replay per run, and still gives the limit.
`survey.by_step` lists which kind of step is to blame and how much. `survey.recovered` lists the runs worth a `find_cause`.
`publish_survey(client, survey, "Hotel bookings, May")` puts it into the web UI, where **All runs together** shows which steps keep
causing trouble.

The limit is a theorem, not a rule of thumb: if failed runs fail again with rate *R* when started over, at most *(1 − R) / δ*
of them contain a step that raised the chance of failing by *δ*. See [How it works](#how-it-works).

### When several steps share the blame

```python
from fathom_sdk import share_blame

print(share_blame(recording, failed).explanation)
```

The blame of a step is how far it raised the chance of failing. The parts of all steps, together with the chance that was there
from the start, add up to 100%. This is an estimate; only `find_cause` proves something.

### Steps that change something

Mark a step that sends, pays or books with `side_effects="write"`. A replay **never carries it out**. If it is called exactly as
before, it returns the recorded result. Otherwise the replay uses a stand-in that you give, or stops:

```python
find_cause(recording, failed, simulate={"book_hotel": lambda hotel: "booked"})
```

### Test a fix

```python
from fathom_sdk import Change, prove_fix

prove_fix(recording, failed, agent=new_agent)                                      # a new version of the agent
prove_fix(recording, failed, step=3, change=Change(input={"prompt": new_prompt}))  # or other input for one step
```

```text
Without the fix, the case failed 10 of 10 times. With it, 0 of 10 times. So the fix works.
```

No idea what to change? Let a model propose rules for the prompt of the guilty step, or of the whole agent if no single step
is guilty. `ask` is any function from text to text:

```python
from fathom_sdk import suggest_fix

found = suggest_fix(recording, failed, cause, ask, goal="the refund must follow the policy")
print(found.rule if found.works else found.explanation)
```

Models like to propose rules that change nothing. Each rule is tried out, and the best one has to prove itself on fresh replays.

### Stop a pull request that makes the agent worse

Save some recordings, failed ones and good ones, and say once what to check:

```python
# fathom_checks.py
from fathom_sdk import Check
from my_agent import agent

refunds = Check(agent, failed=lambda run: run.result != "refunded", cases="cases/*.json")
```

`fathom check fathom_checks.py --save` measures the agent of today. From then on this step in a GitHub workflow measures again and fails if
the agent became worse. A change that makes no difference is stopped at most 5% of the time.

```yaml
- uses: PrashleshPratapSingh/Fathom@main
  with: { file: fathom_checks.py }
```

`recording.save("cases/refund.json")` writes real inputs and outputs into the file: look at it before you commit it. In your own tests,
`fail_rate(Recording.load("cases/refund.json", agent), failed)` gives you the plain number.

### Rewind your own runs in the web UI

Use `FathomClient()`, and keep the program running with `serve_replays(client, [recording])`.

## How it works

```mermaid
flowchart LR
    A[Record<br/>one failed run] --> B[Replay<br/>from different steps]
    B --> C[Search<br/>for the step]
    C --> D[Prove<br/>on fresh replays]
    D --> E[Fix<br/>and test the fix]
    E --> F[Lock<br/>as a regression test]
```

1. **Record.** Your agent runs once, and Fathom keeps what each step returned.
2. **Replay.** To replay from step *k*, your own code runs again. Steps before *k* return their recorded results without calling
   the model. From *k* on, everything is live.
3. **Search.** Redoing the decisive step, or anything before it, gives the run a new chance. Redoing only what comes later does
   not. So the failure rate jumps right after the decisive step. Agents are random, so every replay is a noisy look at that jump.
   A Bayesian search picks the replay that teaches the most per model call, and "no single step" is a possible answer.
4. **Prove.** Fresh replays come in pairs: one redoes this step, one keeps it and redoes the rest. Fathom bets on the difference
   and stops as soon as the evidence is strong enough. A step that makes no difference is called proven at most 5% of the time,
   whatever the search believed.

**Why a survey can rule steps out.** While an agent runs, its chance of failing moves up and down from step to step, but on
average it goes nowhere: it is a martingale, like a fair game. So if the failures of an agent nearly always come back, no step can
have moved that chance much, however suspicious one looks in the trace. The [draft paper](paper/fathom.tex) has the proof, and
[a test](tests/benchmarks/test_laws.py) checks it in exact arithmetic on random agents.

[ARCHITECTURE.md](ARCHITECTURE.md) explains every part. The statistics are in the draft paper, [paper/fathom.tex](paper/fathom.tex).

## Results

**On failures as they came.** 220 runs of two small agents on Qwen3-4B, one per task, none picked by hand. 150 failed. We replayed
every model step several times to learn the right answer, then let Fathom search.

| | Quick (default) | Thorough (`confidence=0.99, budget=200`) |
|---|---|---|
| When it says "proven", the step really changed the outcome | **100%** of 347 | **100%** of 390 |
| Says "no single step" when there is none | **100%** | **100%** |
| Names a decisive step when there is one (20 runs) | 84% | 90% |
| … on the 9 of them that we measured 10 times per step | **98%** | **100%** |
| … on the 11 that we measured only 4 times per step | 72% | 84% |
| Replays per search | 21 | 61 |

So you can act on a proof. A missing answer is weaker evidence. In the last row the right answer is itself uncertain, because four
replays per step measure it badly, so part of the 28% may be our measurement and not the search. More runs, measured better, have to show how much.

The search was tuned on made-up runs only, but while improving it we looked at these 150 failures to see where it went wrong. So we
also tested it on runs made after it was finished: 42 failures of a larger model, Qwen3-8B. There 93 of 93 proofs were right,
"no single step" was always right, and a decisive step was named in 92% of the searches, though only 3 runs had one.
Tables round, so "100%" means that no mistake turned up, not that none can happen. The guarantee is the 5% limit [above](#how-it-works).

The limit from the survey held as well: 90% of the failed runs failed again when started over, which allows a decisive step in at most 19% of them,
and measuring every step found one in 13%.

**On a larger model.** We gave Qwen3-8B 53 of the same tasks. It failed 42, the smaller model 37. Started over, its failed runs
failed again just as often: 90% against 89%. So here, too, most failures are not the fault of one step. Every number is in
[laws.md](benchmarks/results/laws.md).

**On agents that other people wrote.** We took two official examples, the airline agent of the OpenAI Agents SDK and the
text-to-SQL agent of smolagents (with at most 8 steps instead of 20), and ran them on Qwen3-4B with tasks that we wrote. 11 of 17 runs failed. Fathom proved a step in 2 of them, and both made a
difference again on new replays. In 8 it said "no single step", and new replays agreed in 7. In the last one it named a step without a
proof. This is a small test that we stopped early: [the table](benchmarks/results/others.md).

**Against other methods.** 40 failed runs of the refund agent: in 20 the model went wrong by itself, in 20 we planted one
wrong reply. Every model step was replayed 20 times.

| | LLM judge | Binary search | Screen and bisect | Causal Agent Replay | Fathom |
|---|---|---|---|---|---|
| Finds the decisive step (18 runs) | 33% | 95% | **97%** | 93% | 94% |
| Says "no single step" when there is none (17 runs) | 0% | 0% | 97% | 94% | **99%** |
| Replays per search | 0 | **24** | 67 | 70 | 29 |
| Model calls per search | 0 | **112** | 304 | 310 | 133 |

What this shows, good and bad:

- Replaying beats asking a model for its opinion by far. The judge here is the same small model.
- The methods that may answer "no single step" are about equally accurate here, and 18 runs cannot separate them. Fathom needs
  fewer than half of their replays.
- "Screen and bisect" is our version of the schedule from [Shen et al.](https://arxiv.org/abs/2610.17633).
  [Causal Agent Replay](https://arxiv.org/abs/2606.08275) is its rule for a single step with 8 replays per step. With 16, it
  needs 140 replays and wrongly names a step in 21% of the searches without one. Its Shapley scores are not compared.
- Binary search is the cheapest, but it always blames some step.
- In 17 of the model's own 20 failures no single step was to blame: it repeats the same mistake. All 18 decisive steps were
  planted ones. For such an agent, `prove_fix` matters more than `find_cause`.
- `prove_fix` also says no. A prompt change that looked right to us left the failure rate where it was, 91% before and 92% after,
  and was not called a fix in any of the 18 failed cases we tried it on.

All of this comes from two small models that run on a laptop. Large hosted models are the next experiment.

<details>
<summary><b>Simulated failures, where we choose the right answer</b></summary>

<br/>

20 steps, 500 runs per row. Each cell: how often the answer was right, and how many replays it took.

| What happens when the decisive step is redone | Binary search | Screen and bisect | Fathom |
|---|---|---|---|
| The run nearly always succeeds | 100%, 35 | 100%, 122 | 100%, **19** |
| It succeeds half the time | 99%, **35** | 81%, 139 | 96%, 63 |
| It succeeds 1 in 5 times | **66%**, 35 | 12%, 100 | 0%, 63 |
| It nearly always succeeds, but later luck also saves 1 in 5 | 6%, 38 | 99%, 149 | 99%, **54** |
| No single step: three share the damage | **87%**, 35 | 81%, 174 | 80%, 93 |
| No step at all: the mistake is always repeated | 0%, 32 | 100%, 56 | 100%, **12** |

The third row is a real weakness: Fathom asks for strong evidence before it names a step, so it does not name one whose redo
rarely helps. Fewer than 1% of searches in any row ended in a proof for a step that makes no difference. These failures partly follow the
assumptions of our own search, which favours it.

</details>

Full tables: [unselected runs and the limit](benchmarks/results/laws.md), [accuracy](benchmarks/results/accuracy.md),
[comparison](benchmarks/results/real.md), [simulation](benchmarks/results/simulated.md). Run the simulation yourself with
`pip install -e ".[dev]"` and `python -m benchmarks.simulate`.

## Limits

- You must be able to tell a bad outcome from a good one in code: `failed(run)`.
- Your agent must be able to run again, on your machine or in a test environment. A log alone cannot be replayed.
- Replays cost model calls: at most 100 replays per search by default, set with `budget`. Use `parallel` if your
  model allows several requests at once. Agents that draw from Python's `random` are still replayed one at a time.
- A "step" includes the untraced code up to the next traced step.
- asyncio tasks, threads and `ThreadPoolExecutor` are followed. Other processes, other pools and other event loops such as
  uvloop are not: a write in another process would really happen.
- An agent object gets a fresh copy for every replay. State in global variables is not reset.
- A traced function that yields is read to its end while recording, before your agent gets the first piece.
- If the model cannot be reached during a replay, Fathom tries again and then gives up with an error. It never counts an
  outage as a failure of your agent.

## Settings and security

| Variable | What it does |
|---|---|
| `FATHOM_API_KEY` | Access key. Set the same value for the server and for your agent |
| `JUDGE_LLM_API_KEY`, `JUDGE_LLM_MODEL` | Optional: a model that comments on each step. Without it, only built-in rules are used |
| `OPENAI_BASE_URL` | Optional: use a local or other OpenAI-compatible server for that model |

Copy [.env.example](.env.example) to `.env` and fill in what you need. `.env` is ignored by git; never commit keys.

> [!IMPORTANT]
> `docker compose` opens the server to your own machine only. Set `FATHOM_API_KEY` before you let others reach it: without a
> key, anyone who can open the page can read your runs and rerun your agents. Arguments whose names look like secrets are
> hidden before they leave your agent, but prompts and outputs are stored as they are.

## Project layout

```text
fathom_sdk/    the Python library and the `fathom` command
js/            the library for JavaScript and TypeScript
backend/       FastAPI server and PostgreSQL storage
frontend/      web UI in React and TypeScript
agents/        example agents: a trip planner, and a refund desk and a number game for a real model
benchmarks/    the experiments behind the results, with their data
docs/          the research question, the path and the reading list
paper/         draft of the paper
site/          the introduction website, one page: open site/index.html
tests/         tests of the library, the agents and the benchmarks
```

## Development

```bash
pip install -e ".[dev]" && pytest                         # library, agents, benchmarks
cd backend && pip install -r requirements.txt && pytest   # needs TEST_DATABASE_URL, a database ending in _test
cd frontend && npm ci && npm test && npm run dev          # web UI on http://localhost:5173
cd js && npm ci && npm run check && npm test              # the JavaScript library, Node 24 for its tests
```

To run the refund agent on a real model, start any OpenAI-compatible server, `pip install -e ".[agents]"`, and run
`python -m agents.refund_desk --base-url <url>`.

### What comes next

- Results on large hosted models, and on failures from agents in daily use
- Shared blame, surveys and fixes in the JavaScript library
- Packages on PyPI and npm

Did you try it on your own agent? [Tell us how it went](https://github.com/PrashleshPratapSingh/Fathom/issues/new?template=tried-it.yml), five short questions.
Bug reports and pull requests are welcome.

## License

[MIT](LICENSE)
