/**
 * Find which step made a run fail, and prove it by running the agent again.
 *
 *     const recording = await record(agent, 'order A1');
 *     const cause = await findCause(recording, (run) => run.result !== 'refund');
 *     console.log(cause.explanation);
 *
 * First a search picks the replays that narrow down the step fastest. Then fresh replays compare "redo this step" with
 * "keep it and redo only what follows". If the step made no difference, it is called proven at most 5% of the time.
 */

import { type Call, type Outcome, type Recording, type Replay, ReplayError, type Simulate, type Step, whyStopped } from './replay.ts';
import { Bet, pairsThatCanProve, StepSearch } from './search.ts';

const ALPHAS = [0.04, 0.01]; // chance of a false proof at the first and at the second attempt
const MOST_PAIRS = 20;

export interface CauseOptions {
  /** The most replays to run, search and proof together. */
  budget?: number;
  /** How sure the search must be before it moves on to the proof. */
  confidence?: number;
  /** Suspicion per step index, from an LLM judge for example. A wrong hint costs replays, not accuracy. */
  hints?: Record<number, number>;
  /** How likely it is, before any replay, that a single step decided. */
  decisive?: number;
  /** Replays to run at the same time. */
  parallel?: number;
  /** Stand-ins for steps that write, by step name. */
  simulate?: Simulate;
}

/** The outcome of a search. `step` is null when no single step decides. */
export interface Cause {
  step: Step | null;
  /** How sure the search was, before the proof. */
  confidence: number;
  proven: boolean;
  explanation: string;
  replays: number;
  pValue: number | null;
  /** How often the run failed when the step was done again, and when it was kept and only later steps were done again. */
  failRateRedone: number | null;
  failRateKept: number | null;
  /** A step that writes and stopped the replays. */
  blockedBy: string | null;
  /** Chance of being the cause, per step. */
  belief: Map<number, number>;
  /** How much each step raised the chance of failing, as far as is known. */
  blame: Map<number, number>;
  /** Per step: how many replays that started there failed, and how many there were. */
  restarts: Map<number, [failed: number, all: number]>;
}

export type Failed<T> = (run: Outcome<T>) => boolean | Promise<boolean>;

export async function findCause<T>(recording: Recording<T>, failed: Failed<T>, options: CauseOptions = {}): Promise<Cause> {
  const { budget = 100, confidence = 0.95, hints, decisive, parallel = 1, simulate } = options;
  if (!(await failed(recording))) throw new Error('this run did not fail, so there is no cause to find');
  const probe = new Probe(recording, failed, Math.max(1, parallel), simulate);
  if (!recording.steps.length || !(await probe.fail([null]))[0]) {
    throw new ReplayError('something outside the traced steps decides the outcome, so no traced step can be blamed');
  }
  const search = new StepSearch(recording.steps.length, { costs: costsFromEachStep(recording), hints, decisive });
  let cause = await attempt(probe, search, budget, confidence, ALPHAS[0]);
  if (cause.pValue !== null && !cause.proven && pairsThatCanProve(ALPHAS[1]) <= Math.floor((budget - probe.count) / 2)) {
    cause = await attempt(probe, search, budget, confidence, ALPHAS[1]);
  }
  cause.replays = probe.count;
  cause.restarts = new Map([...probe.restarts].sort(([a], [b]) => a - b));
  const changed = probe.changedInputs;
  if (changed.length) {
    cause.explanation +=
      ` Note: even with every step restored, ${changed.length} of ${recording.steps.length} steps got other inputs than in the recording, first ` +
      `'${recording.steps[changed[0]].name}' (steps[${changed[0]}]). A new id or the time of day is harmless. Something the agent remembers from the run before is not.`;
  }
  return cause;
}

/** Searches until sure enough, then tries to prove it. */
async function attempt(probe: Probe, search: StepSearch, budget: number, confidence: number, alpha: number): Promise<Cause> {
  const reserve = Math.min(20, Math.floor(budget / 3));
  while (probe.count < budget - reserve && !search.isSettled(confidence)) {
    const starts = search.nextProbes(Math.min(probe.parallel, budget - reserve - probe.count));
    const outcomes = await probe.fail(starts);
    outcomes.forEach((outcome, i) => outcome !== null && probe.learn(search, starts[i], outcome));
    if (probe.isStuck) break;
  }
  const [index, sure] = search.best();
  const cause: Cause = {
    step: null, confidence: sure, proven: false, explanation: '', replays: 0, pValue: null, failRateRedone: null, failRateKept: null,
    blockedBy: null, belief: new Map(search.allowed.map((step, i) => [step, search.posterior()[i + 1]])), blame: search.blame(), restarts: new Map(),
  };
  if (probe.isStuck) explainBlock(cause, probe);
  else if (index === null) {
    const { history } = probe;
    cause.explanation = history.every(Boolean)
      ? `The run always failed again (${history.length} of ${history.length} replays), whichever step it restarted from. ` +
        'The agent repeats this mistake, so look at its prompt, model or tools rather than at one step.'
      : 'The run sometimes recovers, but no single step makes the difference.';
  } else {
    cause.step = probe.recording.steps[index];
    await prove(cause, cause.step, probe, search, budget, alpha);
  }
  return cause;
}

/** Compares redoing the step with keeping it, on replays the search has not seen, until the difference is clear. */
async function prove(cause: Cause, step: Step, probe: Probe, search: StepSearch, budget: number, alpha: number) {
  const following = step.index + 1 < probe.recording.steps.length ? step.index + 1 : null;
  const name = `'${step.name}' (steps[${step.index}])`;
  const bet = new Bet(...search.rates(step.index));
  const redone: boolean[] = [];
  const kept: boolean[] = [];
  for (;;) {
    const room = Math.min(MOST_PAIRS - redone.length, Math.floor((budget - probe.count) / 2));
    if (room <= 0 || bet.pValue <= alpha || bet.isHopeless) break;
    const pairs = Math.min(room, Math.max(1, Math.floor(probe.parallel / 2)));
    const outcomes = await probe.fail(Array.from({ length: 2 * pairs }, (_, i) => (i % 2 ? following : step.index)));
    if (outcomes.includes(null)) {
      // Leaving this replay out would bias the comparison: runs that write may end well more often than others.
      return explainBlock(cause, probe, `The search points at ${name}, but this cannot be proven yet. `);
    }
    for (let i = 0; i < outcomes.length; i += 2) {
      bet.add(outcomes[i]!, outcomes[i + 1]!);
      redone.push(outcomes[i]!);
      kept.push(outcomes[i + 1]!);
    }
  }
  if (!redone.length) {
    cause.explanation = `The search points at ${name}, but no replays were left to prove it.`;
    return;
  }
  const count = (outcomes: boolean[]) => outcomes.filter(Boolean).length;
  cause.pValue = bet.pValue;
  cause.failRateRedone = count(redone) / redone.length;
  cause.failRateKept = count(kept) / kept.length;
  cause.proven = bet.pValue <= alpha;
  if (!cause.proven) {
    for (const outcome of redone) probe.learn(search, step.index, outcome);
    if (following !== null) for (const outcome of kept) probe.learn(search, following, outcome);
  }
  cause.explanation =
    `Doing ${name} again, the run failed ${count(redone)} of ${redone.length} times. ` +
    `Keeping it and redoing only what follows, it failed ${count(kept)} of ${kept.length} times. ` +
    (cause.proven ? 'So this step decided the failure.' : 'That is not enough to prove it.');
}

function explainBlock(cause: Cause, probe: Probe, start = '') {
  const [name, stops] = [...probe.blocked].sort(([, a], [, b]) => b.length - a.length)[0];
  cause.blockedBy = name;
  cause.explanation = `${start}Replays called '${name}' in a new way and stopped there. ${whyStopped(stops[0])}.`;
}

/** Runs replays and judges them, keeping count. */
class Probe {
  count = 0;
  readonly history: boolean[] = [];
  readonly blocked = new Map<string, Call[]>();
  readonly restarts = new Map<number, [number, number]>();
  changedInputs: number[] = [];
  readonly recording: Recording<any>;
  readonly parallel: number;
  private readonly failed: Failed<any>;
  private readonly simulate: Simulate | undefined;

  constructor(recording: Recording<any>, failed: Failed<any>, parallel: number, simulate?: Simulate) {
    this.recording = recording;
    this.failed = failed;
    this.parallel = parallel;
    this.simulate = simulate;
  }

  /** Replays from each of these steps (null restores everything). An outcome of null means that a write stopped it. */
  async fail(starts: (number | null)[]): Promise<(boolean | null)[]> {
    const outcomes: (boolean | null)[] = [];
    for (let i = 0; i < starts.length; i += this.parallel) {
      outcomes.push(...(await Promise.all(starts.slice(i, i + this.parallel).map((start) => this.one(start)))));
    }
    return outcomes;
  }

  private async one(start: number | null): Promise<boolean | null> {
    const run = await this.recording.replay(start, {}, { simulate: this.simulate });
    this.count++;
    if (run.stoppedAt) {
      this.blocked.set(run.stoppedAt.name, [...(this.blocked.get(run.stoppedAt.name) ?? []), run.stoppedAt]);
      return null;
    }
    const outage = outageOf(run);
    if (outage) throw new ReplayError(`a model call did not get through, so this replay says nothing: ${outage}`, { cause: outage });
    const outcome = Boolean(await this.failed(run));
    if (start === null) this.changedInputs = run.changedInputs;
    else {
      const [failed, all] = this.restarts.get(start) ?? [0, 0];
      this.restarts.set(start, [failed + Number(outcome), all + 1]);
    }
    return outcome;
  }

  learn(search: StepSearch, step: number, outcome: boolean) {
    search.update(step, outcome);
    this.history.push(outcome);
  }

  get isStuck(): boolean {
    const blocked = [...this.blocked.values()].reduce((n, stops) => n + stops.length, 0);
    return blocked >= 3 && blocked > this.history.length;
  }
}

/** The error that ended the run, if it is a model call that did not get through. The agent is not to blame for that. */
function outageOf(run: Replay): unknown {
  const last = run.calls.filter((call) => call.kind === 'llm_call').at(-1);
  if (!last?.hasError) return null;
  for (let error: any = last.error; error; error = error.cause) {
    const status = error.status ?? error.statusCode;
    if (status === 401 || status === 402 || status === 403 || status === 408 || status === 429 || status >= 500) return last.error;
    if (/^(ECONN|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|UND_ERR)/.test(String(error.code ?? ''))) return last.error;
  }
  return null;
}

/** Model calls a replay from each step has to repeat, plus one for the rest. */
function costsFromEachStep(recording: Recording<any>): number[] {
  let calls = 1;
  return recording.steps
    .map((step) => step)
    .reverse()
    .map((step) => (calls += Number(step.kind === 'llm_call' || step.kind === 'agent_decision')))
    .reverse();
}
