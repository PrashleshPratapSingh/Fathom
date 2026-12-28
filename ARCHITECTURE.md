# Architecture

Three parts. The SDK does the work, inside the agent's own process. There is one for Python and a smaller one for JavaScript. The backend stores what happened. The UI shows it.

```
 your agent's process                         server                         browser
┌───────────────────────────┐   steps    ┌──────────────────┐   JSON   ┌──────────────┐
│ agent + @fathom_trace     │ ─────────► │ FastAPI          │ ◄──────► │ React UI     │
│ record, replay,           │   causes   │ checks each step │          │              │
│ find_cause, prove_fix     │ ─────────► │                  │          │ edit a step, │
│ serve_replays             │ ◄───────── │ queue of rewinds │ ◄─────── │ rewind       │
└───────────────────────────┘   claims   └────────┬─────────┘          └──────────────┘
                                                  ▼
                                             PostgreSQL
```

The server never runs an agent and never invents an output. A rewind asked for in the UI waits in a queue until the
process that owns the agent (`serve_replays`) takes it, runs it, and reports what really happened.

## SDK: `fathom_sdk/`

| File | What it does |
|---|---|
| `tracer.py` | `@fathom_trace`: turns a sync or async function, or a generator, into a step |
| `model.py` | `trace_model`: wraps the calls of an OpenAI- or Anthropic-style client, so they need no decorator |
| `langchain.py`, `openai_agents.py`, `crewai.py`, `smolagents.py` | One line that traces every model and tool call of that framework, for the whole program |
| `frameworks.py` | What these four share: wrapping the methods of a base class and of all its subclasses, also later ones |
| `streams.py` | Passes a traced generator's pieces on. Under `record` it is read to the end first, so it is one finished step |
| `threads.py` | Carries a recording or replay into threads and asyncio tasks the agent starts, so writes are held back there too |
| `state.py` | Copies an agent that is an object, so every replay starts with the memory the recording started with |
| `loops.py` | One event loop for all runs of a thread, because clients keep connections that belong to a loop |
| `context.py` | Which run and step the current call belongs to |
| `client.py` | Sends steps in batches from a background thread. Never blocks or breaks the agent |
| `clock.py` | Start and end times that stay in order where the system clock is coarse |
| `serialize.py` | Makes any value JSON, cuts long ones, hides arguments that look like secrets |
| `replay.py` | `record`, `Recording.replay`, `certify`, `save` and `load` |
| `codec.py` | Exact save format for step outputs. Refuses what it cannot restore |
| `search.py` | The statistics: `StepSearch`, the proof `Bet` and the exact test. No I/O |
| `estimate.py` | `estimate_cost`: lets the search loose on made-up failures of the same shape, so the price is known before |
| `attempt.py` | Replays and their verdicts, one by one or side by side. Runs one again if the model could not be reached |
| `survey.py` | `survey_failures`: whether single steps can be to blame at all, and which kind of step is |
| `cause.py` | `find_cause`: search, then proof on fresh replays |
| `blame.py` | `share_blame`: how much each step contributed when several did |
| `fix.py` | `prove_fix` and `fail_rate` |
| `suggest.py` | `suggest_fix`: a model proposes rules for the prompt of the guilty step or of the whole agent, replays decide |
| `check.py` | `Check`: how often saved cases fail now, compared with a stored result |
| `importer.py`, `otel.py` | Reads traces of Langfuse and OpenTelemetry into runs that can be shown, but not replayed |
| `cli.py`, `demo.py` | The command `fathom` with `demo`, `import` and `check` |
| `publish.py` | Sends causes, surveys and replays to the backend, and serves rewinds |

### Replay rules

1. The agent function itself runs every time. A step is recognised by its name and place among its siblings, so
   parallel calls match in any order. A thread, a pool task or an asyncio task counts as a place, numbered where it
   was started. Steps are listed branch by branch, not by the clock.
2. Steps listed before the cut return a copy of their recorded output or raise the recorded error, except those that
   contain the cut. So replaying one parallel branch leaves the branches before it alone.
3. From the cut on, steps run. A step with `side_effects` "write" or "unknown" does not: an identical recorded call
   returns its recorded result, a stand-in from `simulate` is used if given, anything else stops the replay.
   A proof with a stopped replay in it proves nothing: leaving that replay out would bias the comparison.
4. Python's and NumPy's global random state is restored before the cut and fresh after it.
5. If the agent calls something unrecorded before the cut, the replay fails with an error. It never guesses.
6. With `parallel`, ordinary agents run in threads and async ones in their own loop. If the recorded run drew from
   Python's or NumPy's random generator, replays run one at a time, because rule 4 needs the generator for itself.

`certify()` restores all steps while running the code between them, and says whether the result is the same.

### Surveying many failures

While an agent runs, its chance of failing moves from step to step with no tendency up or down: it is a martingale. Two
facts about *failed* runs follow; the proofs are in the paper, and `tests/benchmarks/test_laws.py` checks them in exact arithmetic.

- If failed runs, started over, fail again with rate R, at most (1 − R)/δ of them have a step that raised the chance
  of failing by δ or more.
- The average blame of a kind of step is its average squared effect over all runs, divided by the failure rate. So it is
  never negative, and over all steps it adds up to 1 − R.

`survey_failures` replays each failed run once from every model call. The difference between the two sides of a step, averaged
over the runs, estimates its blame. An exact sign-flip test, corrected for the number of kinds, says whether it matters.

### Finding the cause

Let f(j) be the chance of failure when everything from step j on is redone. `StepSearch` treats f as a hidden chain on eleven levels, read from
the end, where the recorded failure is certain, to the first step. From step to step f stays, drifts a little, or, rarely, jumps. Each replay is
a coin flip from f(j). The two passes of the forward-backward algorithm give the exact chance for "the last jump is at step k", for every k, and for "there
is no jump". The next replay is the one with the highest expected information per model call. In a run of more than 24 steps, neighbours are looked at
together until the replays point at them.

`find_cause` stops at 95% or when the budget runs out. For "no step" the replays alone must also speak against the steps, 100 to 1 by default. Otherwise a low
expectation (`decisive`) would prove itself, and most of the rare guilty steps would be missed.

The proof, `Bet`, uses fresh replays in pairs: one from step k, one from the step after it. It starts with 1 and bets on "the second fails and the first does not".
If step k makes no difference, no way of betting wins on average, so the money ever reaches 25 at most 4% of the time (Ville's inequality), however often
one looks. An obvious step is proven after three or four pairs. If a proof fails, its replays go into the search, and a second proof that needs 100 may
follow. Together they err at most 5% of the time.

`share_blame` uses the same chain but expects several jumps, and spends its replays where f is known least. Its shares are estimates.

A failure can have two decisive steps. If redoing the proven one still leaves 30% failures or more, the explanation says so, and
`steps=range(0, k)` searches only the steps before it. `Cause.restarts` counts, for every step, the replays that started there and how many failed.

### Suggesting a fix

`suggest_fix` shows a model the guilty step, its answer, and an answer that turned out well if a replay had one. If no single step is guilty, it shows
the whole run instead, and a rule goes into every model call (`Change(every=…)`). The model proposes up to four rules.
Each is added to the prompt of that step and tried on four replays. The best one then faces a `Bet` of its own on fresh replays, so choosing the
luckiest of four cannot pass for a proof.

### Checking a pull request

`fathom check` runs every saved case again and compares all counts together with those in `fathom-baseline.json`. The exact test keeps each case apart, so
an easy case cannot hide a hard one. `action.yml` in the root of the repository makes it a step for GitHub Actions.

## JavaScript SDK: `js/src/`

The package `fathom-replay` has no dependencies and records, replays, searches and proves in the same way. `replay.ts` follows calls with `AsyncLocalStorage` and
matches them by name, parent and input. `search.ts` is a translation of `search.py`: `tests/sdk/test_search_cases.py` writes the numbers of the Python version
into `js/test/search-cases.json`, and the tests of both languages compare with them. `ai.ts` wraps models and tools of the Vercel AI SDK. The website carries a small
copy of `search.ts`, which `js/test/site.test.ts` holds against the original.

## Backend: `backend/app/`

| Endpoint (under `/api/v1`) | |
|---|---|
| `POST /traces/runs`, `/traces/spans`, `/traces/spans/batch`, `/traces/runs/{id}/finish` | Store runs and steps. Safe to repeat and in any order |
| `GET /runs`, `GET /runs/{id}/dag` | Run list; one run with steps, checks and cause |
| `POST /runs/{id}/cause` | Store the outcome of `find_cause` |
| `GET /causes` | The causes found in all runs, for the overview |
| `POST /surveys`, `GET /surveys` | Store and list the outcomes of `survey_failures` |
| `POST /runs/{id}/evaluate`, `GET` the same | Check all steps in the background; progress |
| `POST /spans/{id}/evaluate`, `POST /evaluations` | Check one step; store a check made elsewhere |
| `POST /runs/{id}/rewind`, `GET /replays/{id}` | Ask for a rewind; its state |
| `POST /replays/claim`, `POST /replays/{id}/finish` | Used by `serve_replays` |

Tables: `trace_runs`, `trace_spans`, `span_links`, `evaluations`, `root_causes`, `surveys`, `replay_jobs`, `replay_workers`,
`check_jobs`. A replayed step is a new row with `rewind_group_id` and `origin_span_id`; recorded rows never change.
The server creates missing tables at start. To change existing ones, add an Alembic migration:
`tests/test_migrations.py` fails if models and migrations differ.

A **check** is a hint, not a proof: built-in rules (errors, failed tool responses, wrong arguments), then an LLM judge
if one is configured. Without a cause from replays, the UI offers the first failed check as the place to start, and
says that it is only that.

`FATHOM_API_KEY` locks every `/api` path except `/api/v1/health`.

## UI: `frontend/src/`

`utils/trace.ts` turns the answer of `/dag` into versions (the original run and each rewind), `utils/dagTransform.ts`
lays out the graph, `components/` draws. `SeaChart` draws the run as a voyage: each point is a step,
and each ship is a replay from the chosen step that ends in the harbour (worked) or on the reef (failed). Its geometry is in `utils/voyage.ts`.
`Restarts` shows the same replays as squares, failed ones first. `Overview` puts all runs side by side: which steps were proven
guilty how often, and what the surveys say. "Plain language" and "Developer" show the same facts with different words.

The web UI and the website share one look, a printed sea chart, with day and night colours. The UI has them in `src/index.css`, the
website at the top of its page. Colour always comes with the word for it, and text has a contrast of at least 4.5 to 1.

| Token | On a sea chart | Day | Night | Use |
|---|---|---|---|---|
| `land` | Land | `#F3D27C` | `#3D3820` | Run list |
| `tidal`, `shoal`, `shallow`, `mid`, `deep` | From the beach to deep water | `#A8C48B` to `#F7FBFC` | `#2C4334` to `#071822` | Surfaces, selected step |
| `home` | Harbour | `#0A6283` | `#6FD0F0` | Worked, passed |
| `sunk` | Warnings to sailors | `#C4106F` | `#FF62B0` | Failed; a solid block is the step that decided it |
| `amber` | | `#DDA92A` | `#E3B341` | Warning |
| `ink` | Coastline | `#11222C` | `#EAF3F6` | Text, borders, main buttons |

## Benchmark: `benchmarks/`

`collect.py` runs the refund agent on a real model, keeps failed runs and measures f(j) for every step.
`compare.py` lets each method search those runs and scores the step it blames.
`fixes.py` tests changes to that agent with `prove_fix`.
`natural.py` collects runs of three agents as they come, without choosing or planting anything.
`laws.py` checks the statements about sets of failures on those runs, and applies them to published benchmark results.
`accuracy.py` measures how often an answer of `find_cause` is right, on made-up, stored and unselected runs.
`unseen.py` tries five small agents of other shapes, each with a mistake hidden in a known place.
`frameworks.py` does the same with four agents built with LangChain and LangGraph.
`others.py` runs two agents that other people wrote, unchanged, on a real model, and tests every answer again on new replays.

## Website: `site/`

One page without a build step. The run at the top is run 1011 of `benchmarks/data/runs.jsonl`, with its measured replays. The text on
the left moves the ship; visitors can also drag it or use the arrow keys. Each ship is one replay or one counted case. The depths are
drawn with WebGL, everything that moves on a 2D canvas above them. Below, visitors pick one of three recorded failures and the real search runs on
its recorded replays, in their browser. `tests/test_site.py` checks the numbers against the results.
