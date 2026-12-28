/**
 * Record one run of an agent, then run the agent's real code again from any step.
 *
 *     const recording = await record(agent, 'order A1');
 *     const replay = await recording.replay(3); // steps 0 to 2 restored, 3 onwards live
 *
 * The agent function itself runs every time. Steps before the restart do not run: they hand back what they returned in
 * the recording. Steps that write are never carried out during a replay, unless they do exactly what they did before,
 * in which case their recorded result is used, or unless `simulate` has a stand-in.
 *
 * Code between traced steps does run again, so anything it changes in the outside world belongs in a traced step, and
 * an agent that remembers things belongs inside the recorded function. `Math.random` is repeated like the steps are.
 */

import { AsyncLocalStorage } from 'node:async_hooks';
import { randomUUID } from 'node:crypto';
import { deserialize, serialize } from 'node:v8';
import type { FathomClient } from './client.ts';

export type Kind = 'llm_call' | 'tool_call' | 'retrieval' | 'processing' | 'agent_decision';
export type SideEffects = 'none' | 'read' | 'write' | 'unknown';

const SIDE_EFFECTS: Partial<Record<Kind, SideEffects>> = { llm_call: 'none', agent_decision: 'none', processing: 'none', retrieval: 'read' };

export interface TraceOptions {
  /** Shown in the app, and how a step is recognised in a replay. The function's name by default. */
  name?: string;
  kind?: Kind;
  /** Decides what may run again. A tool call counts as "unknown", which is treated like "write", until you say otherwise. */
  sideEffects?: SideEffects;
  model?: string;
}

/** What the tracer knows about a function. */
export interface Traced extends Required<Omit<TraceOptions, 'model'>> {
  model: string | null;
}

/** One traced call, as recorded. */
export interface Step extends Traced {
  index: number;
  id: string;
  parent: string | null;
  input: unknown[];
  output: unknown;
  error: unknown;
  hasError: boolean;
  isAsync: boolean;
  finished: boolean;
  hasChildren: boolean;
  copyable: boolean;
  startedAt: number;
  latencyMs: number;
  /** State of `Math.random` after the step. */
  random: number;
}

/** One traced call from the point where a replay went live. */
export interface Call extends Traced {
  how: 'ran' | 'simulated' | 'edited' | 'reused' | 'stopped';
  id: string;
  parent: string | null;
  input: unknown[];
  recorded: Step | null;
  output: unknown;
  error: unknown;
  hasError: boolean;
  startedAt: number;
  latencyMs: number;
}

/** What to do differently at the step a replay starts from: return `output` without running, or run with other arguments. */
export interface Change {
  output?: unknown;
  input?: unknown[];
}

export interface Outcome<T = unknown> {
  result: T | undefined;
  error: unknown;
}

export interface Replay<T = unknown> extends Outcome<T> {
  fromStep: number | null;
  stoppedAt: Call | null;
  calls: Call[];
  restored: number;
  /** Restored steps that were called with other inputs than in the recording. */
  changedInputs: number[];
}

export type Simulate = Record<string, (...args: any[]) => unknown>;
type Agent = (...args: any[]) => unknown;

export class ReplayError extends Error {
  override name = 'ReplayError';
}

const OTHER_PATH =
  'The code between the traced steps did not do the same as in the recording. It may depend on the time or on something ' +
  'the agent remembers from the run before. Trace what decides this, or create the agent inside the recorded function.';

interface Place {
  session: Session;
  /** The enclosing step. */
  at: { id: string; step: Step | null } | null;
}

const place = new AsyncLocalStorage<Place>();

// ── Tracing ──

/** Marks a function as a step. It behaves as before; while a run is recorded or replayed, its calls are kept or restored. */
export function trace<F extends (...args: any[]) => any>(fn: F, options: TraceOptions = {}): F {
  const kind = options.kind ?? 'tool_call';
  const traced: Traced = {
    name: options.name ?? (fn.name || 'step'),
    kind,
    sideEffects: options.sideEffects ?? SIDE_EFFECTS[kind] ?? 'unknown',
    model: options.model ?? null,
  };
  const wrapped = function (this: unknown, ...args: any[]) {
    const here = place.getStore();
    if (!here) return fn.apply(this, args);
    return here.session.call(traced, (...given: any[]) => fn.apply(this, given), args, here.at, fn.constructor.name === 'AsyncFunction');
  };
  Object.defineProperty(wrapped, 'name', { value: traced.name });
  return wrapped as F;
}

/** Traces methods of an object in place: `traceMethods(openai.chat.completions, { create: { kind: 'llm_call' } })`. */
export function traceMethods<T extends object>(target: T, methods: { [K in keyof T]?: TraceOptions }): T {
  for (const name of Object.keys(methods) as (keyof T & string)[]) {
    const method = target[name];
    if (typeof method !== 'function') throw new TypeError(`'${name}' is not a method`);
    target[name] = trace(method as any, { name, ...methods[name] }) as T[typeof name];
  }
  return target;
}

// ── Recording ──

export class Recording<T = unknown> implements Outcome<T> {
  steps: Step[] = [];
  result: T | undefined;
  error: unknown;
  /** The run in the app, if the recording was made with a client. */
  runId: string | null = null;
  readonly agent: Agent;
  readonly args: unknown[];
  readonly seed: number;

  constructor(agent: Agent, args: unknown[], seed: number) {
    this.agent = agent;
    this.args = args;
    this.seed = seed;
  }

  /** Runs the agent again. Without `fromStep`, every step is restored. */
  async replay(fromStep: number | null = null, change: Change = {}, { simulate = {} }: { simulate?: Simulate } = {}): Promise<Replay<T>> {
    if (fromStep !== null && !this.steps[fromStep]) {
      throw new ReplayError(`there is no step ${fromStep}: the recording has ${this.steps.length} steps`);
    }
    return new ReplaySession(this, fromStep, change, simulate).run();
  }

  /** The recording as bytes. They hold the real step outputs, so treat them as private data. */
  save(): Uint8Array {
    const broken = this.steps.find((step) => !step.copyable);
    if (broken) throw new ReplayError(`the output of step ${broken.index} '${broken.name}' cannot be copied or saved`);
    const { steps, result, error, runId, args, seed } = this;
    return serialize({ format: 1, steps, result, error, runId, args, seed });
  }

  /** Reads a saved recording. `agent` is the function that was recorded. Only load files that you trust. */
  static load<A extends Agent>(bytes: Uint8Array, agent: A): Recording<Awaited<ReturnType<A>>> {
    const data = deserialize(bytes);
    if (data?.format !== 1) throw new ReplayError('this was written by another version of Fathom');
    const recording = new Recording<Awaited<ReturnType<A>>>(agent, data.args, data.seed);
    const { steps, result, error, runId } = data;
    return Object.assign(recording, { steps, result, error, runId });
  }
}

/** Runs `agent(...args)` once and keeps what every traced step returned. An error is kept in `recording.error`. */
export async function record<A extends Agent>(agent: A, ...args: Parameters<A>): Promise<Recording<Awaited<ReturnType<A>>>> {
  return recordWith({}, agent, ...args);
}

/** `record`, and sends the run to the Fathom app. */
export async function recordWith<A extends Agent>(
  { client, name }: { client?: FathomClient; name?: string },
  agent: A,
  ...args: Parameters<A>
): Promise<Recording<Awaited<ReturnType<A>>>> {
  const recording = await new RecordSession(agent, args).run();
  client?.publishRun(recording, name ?? (agent.name || 'agent'));
  return recording as Recording<Awaited<ReturnType<A>>>;
}

// ── Sessions: what happens at each traced call while recording or replaying ──

abstract class Session {
  random = 0;

  abstract call(traced: Traced, run: (...args: any[]) => unknown, args: unknown[], at: Place['at'], isAsync: boolean): unknown;

  /** The next value of `Math.random`: mulberry32, whose whole state is one number. */
  nextRandom(): number {
    this.random = (this.random + 0x6d2b79f5) | 0;
    let t = Math.imul(this.random ^ (this.random >>> 15), 1 | this.random);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 2 ** 32;
  }

  protected async runAgent(agent: Agent, args: unknown[]): Promise<{ result: unknown; error: unknown }> {
    repeatRandom();
    try {
      return { result: await place.run({ session: this, at: null }, () => agent(...copied(args))), error: undefined };
    } catch (error) {
      return { result: undefined, error: error ?? new Error('the agent threw nothing') };
    }
  }
}

const ownRandom = Math.random;

/** Makes `Math.random` repeatable for code inside a recorded or replayed run. Other code gets the usual one. */
function repeatRandom() {
  if (Math.random !== ownRandom) return;
  Math.random = () => place.getStore()?.session.nextRandom() ?? ownRandom();
}

const freshSeed = () => Math.floor(ownRandom() * 2 ** 32) | 0;

class RecordSession extends Session {
  private readonly recording: Recording;

  constructor(agent: Agent, args: unknown[]) {
    super();
    this.random = freshSeed();
    this.recording = new Recording(agent, copied(args), this.random);
  }

  async run(): Promise<Recording> {
    const { result, error } = await this.runAgent(this.recording.agent, this.recording.args);
    return Object.assign(this.recording, { result: copyOf(result).value, error });
  }

  call(traced: Traced, run: (...args: any[]) => unknown, args: unknown[], at: Place['at']): unknown {
    const { steps } = this.recording;
    const step: Step = {
      ...traced,
      index: steps.length,
      id: randomUUID(),
      parent: at?.id ?? null,
      input: copied(args),
      output: undefined,
      error: undefined,
      hasError: false,
      isAsync: false,
      finished: false,
      hasChildren: false,
      copyable: true,
      startedAt: Date.now(),
      latencyMs: 0,
      random: 0,
    };
    steps.push(step);
    if (at?.step) at.step.hasChildren = true;
    const started = performance.now();
    const end = (fields: Partial<Step>) =>
      Object.assign(step, fields, { finished: true, random: this.random, latencyMs: performance.now() - started });
    return settle(
      () => place.run({ session: this, at: { id: step.id, step } }, () => run(...args)),
      (output, isAsync) => {
        const { value, isCopy } = copyOf(output);
        end({ output: value, copyable: isCopy, isAsync });
      },
      (error, isAsync) => end({ error, hasError: true, isAsync }),
    );
  }
}

class ReplaySession extends Session {
  private readonly recording: Recording<any>;
  private readonly cut: Step | null;
  private readonly around = new Set<string>(); // the steps that contain the cut
  private readonly change: Change;
  private readonly simulate: Simulate;
  private readonly used = new Set<Step>();
  private readonly replay: Replay<any>;
  private readonly halted: Promise<void>;
  private halt!: () => void;
  private isLive = false;
  private reachedCut: boolean;
  private problem: string | null = null;

  constructor(recording: Recording<any>, fromStep: number | null, change: Change, simulate: Simulate) {
    super();
    this.recording = recording;
    this.cut = fromStep === null ? null : recording.steps[fromStep];
    for (let step = this.cut; step; step = this.parentOf(step)) this.around.add(step.id);
    this.change = change;
    this.simulate = simulate;
    this.random = recording.seed;
    // Nothing lies before the first step. So the agent may take any path from there, as a fixed agent often does.
    this.reachedCut = fromStep === 0 && !('output' in change) && !change.input;
    this.halted = new Promise((resolve) => (this.halt = resolve));
    this.replay = { result: undefined, error: undefined, fromStep, stoppedAt: null, calls: [], restored: 0, changedInputs: [] };
  }

  async run(): Promise<Replay<any>> {
    const { recording, replay } = this;
    // A stopped agent is left waiting at the step that stopped it, so its own error handling never sees that.
    const outcome = await Promise.race([this.runAgent(recording.agent, recording.args), this.halted]);
    if (this.problem) throw new ReplayError(this.problem);
    if (replay.stoppedAt) return replay;
    if (this.cut && !this.reachedCut) {
      throw new ReplayError(`the agent finished without reaching step ${this.cut.index} '${this.cut.name}'. ${OTHER_PATH}`);
    }
    return Object.assign(replay, outcome);
  }

  private parentOf(step: Step): Step | null {
    return step.parent === null ? null : (this.recording.steps.find((s) => s.id === step.parent) ?? null);
  }

  /**
   * The recorded counterpart of a call: the same function, called from the same step. Calls that run side by side may
   * come in another order than before, so one with the same input goes first.
   */
  private counterpart(name: string, parent: Step | null, input: unknown[], at: Place['at']): Step | null {
    if (at && !parent) return null; // inside a step that was not recorded
    const open = this.recording.steps.filter((s) => s.name === name && s.parent === (parent?.id ?? null) && !this.used.has(s));
    const wanted = fingerprint(input);
    const found = open.find((s) => fingerprint(s.input) === wanted && (!this.reachedCut || s.index >= (this.cut?.index ?? 0))) ?? open[0] ?? null;
    if (found) this.used.add(found);
    return found;
  }

  private goLive() {
    if (this.isLive) return;
    this.isLive = true;
    this.random = freshSeed();
  }

  private stop(problem: string | null, isAsync: boolean): unknown {
    this.problem ??= problem;
    this.halt();
    if (isAsync) return new Promise(() => {});
    throw new ReplayError(problem ?? 'the replay stopped here');
  }

  call(traced: Traced, run: (...args: any[]) => unknown, args: unknown[], at: Place['at'], isAsync: boolean): unknown {
    // A promise that never settles is returned only where a promise is expected.
    isAsync ||= this.recording.steps.some((step) => step.name === traced.name && step.isAsync);
    if (this.problem || this.replay.stoppedAt) return this.stop(null, isAsync);
    const input = copied(args);
    const recorded = this.counterpart(traced.name, at?.step ?? null, input, at);
    const isCut = recorded !== null && recorded === this.cut;

    if (isCut) {
      this.reachedCut = true;
      this.goLive();
      if ('output' in this.change) {
        this.note('edited', traced, input, recorded, at, { output: this.change.output });
        const output = copyOf(this.change.output).value;
        return recorded.isAsync ? Promise.resolve(output) : output;
      }
      if (this.change.input) args = copied(this.change.input);
    } else if (!recorded && !this.reachedCut && !this.isLater(at)) {
      return this.stop(`the agent called '${traced.name}', which was not recorded at this point. ${OTHER_PATH}`, isAsync);
    } else if (recorded && this.isPast(recorded)) {
      if (fingerprint(input) !== fingerprint(recorded.input)) this.replay.changedInputs.push(recorded.index);
      return this.restore(recorded, recorded.isAsync);
    } else if (!recorded || !this.around.has(recorded.id)) {
      this.goLive();
    }

    let how: Call['how'] = 'ran';
    const given = isCut && this.change.input ? args : input;
    if ((traced.sideEffects === 'write' || traced.sideEffects === 'unknown') && !recorded?.hasChildren) {
      const wanted = fingerprint(given);
      const same = this.recording.steps.find((s) => s.name === traced.name && s.finished && fingerprint(s.input) === wanted);
      if (Object.hasOwn(this.simulate, traced.name)) {
        run = this.simulate[traced.name];
        how = 'simulated';
      } else if (same) {
        this.note('reused', traced, given, recorded, at, { output: same.output, error: same.error, hasError: same.hasError });
        return this.restore(same, same.isAsync);
      } else {
        this.replay.stoppedAt = this.note('stopped', traced, given, recorded, at);
        return this.stop(null, isAsync);
      }
    }
    const call = this.note(how, traced, given, recorded, at);
    const started = performance.now();
    const end = (fields: Partial<Call>) => Object.assign(call, fields, { latencyMs: performance.now() - started });
    return settle(
      () => place.run({ session: this, at: { id: call.id, step: recorded } }, () => run(...args)),
      (output) => end({ output }),
      (error) => end({ error, hasError: true }),
    );
  }

  /** Whether this step lies before the cut, and does not contain it. */
  private isPast(step: Step): boolean {
    return !this.cut || (step.index < this.cut.index && step.finished && !this.around.has(step.id));
  }

  /** Whether a call is made inside a step that comes after the cut, in a branch that runs at the same time. */
  private isLater(at: Place['at']): boolean {
    return at !== null && (at.step === null || (!this.isPast(at.step) && !this.around.has(at.step.id)));
  }

  private note(how: Call['how'], traced: Traced, input: unknown[], recorded: Step | null, at: Place['at'], fields: Partial<Call> = {}): Call {
    const call: Call = {
      ...traced, how, id: randomUUID(), parent: at?.id ?? null, input, recorded,
      output: undefined, error: undefined, hasError: false, startedAt: Date.now(), latencyMs: 0, ...fields,
    };
    this.replay.calls.push(call);
    return call;
  }

  private restore(step: Step, isAsync: boolean): unknown {
    if (!step.copyable) {
      return this.stop(
        `step ${step.index} '${step.name}' returned a value that cannot be copied. If it is a stream, trace a function that reads it to the end and returns the text`,
        isAsync,
      );
    }
    this.replay.restored++;
    if (!this.isLive) this.random = step.random;
    if (step.hasError) {
      if (isAsync) return Promise.reject(step.error);
      throw step.error;
    }
    const output = copyOf(step.output).value;
    return isAsync ? Promise.resolve(output) : output;
  }
}

/** What to tell people when a replay stopped before this call. */
export function whyStopped(call: Call): string {
  const simulate = `Pass simulate: { '${call.name}': ... } to say what it would return`;
  return call.sideEffects === 'write'
    ? `'${call.name}' writes, so it was not run. ${simulate}`
    : `'${call.name}' may write, so it was not run. If it only reads, trace it with sideEffects: 'read'. If it writes: ${simulate}`;
}

// ── Values ──

/** Runs something that may or may not be async, and reports how it ended. Returns or throws the same. */
function settle(run: () => unknown, onResult: (output: unknown, isAsync: boolean) => void, onError: (error: unknown, isAsync: boolean) => void): unknown {
  let output: unknown;
  try {
    output = run();
  } catch (error) {
    onError(error, false);
    throw error;
  }
  if (typeof (output as PromiseLike<unknown> | null)?.then !== 'function') {
    onResult(output, false);
    return output;
  }
  return (output as PromiseLike<unknown>).then(
    (value) => {
      onResult(value, true);
      return value;
    },
    (error) => {
      onError(error, true);
      throw error;
    },
  );
}

/** A copy, or the value itself if it cannot be copied. */
function copyOf<V>(value: V): { value: V; isCopy: boolean } {
  try {
    return { value: structuredClone(value), isCopy: true };
  } catch {
    return { value, isCopy: false };
  }
}

/** Copies what can be copied, argument by argument. */
const copied = (args: unknown[]) => args.map((arg) => copyOf(arg).value);

/** The same text for the same content, whatever the order of keys. Functions and class instances count by their data. */
export function fingerprint(value: unknown): string {
  const seen = new Set<unknown>();
  const plain = (v: unknown): unknown => {
    if (typeof v === 'bigint' || typeof v === 'symbol') return String(v);
    if (typeof v === 'function') return `<${v.name}>`;
    if (v === undefined) return '<undefined>';
    if (v === null || typeof v !== 'object') return v;
    if (seen.has(v)) return '<again>';
    seen.add(v);
    try {
      if (v instanceof Date) return `<date ${v.getTime()}>`;
      if (v instanceof Map) return ['<map>', ...[...v].map(plain)];
      if (v instanceof Set) return ['<set>', ...[...v].map(plain)];
      if (Array.isArray(v)) return v.map(plain);
      if (ArrayBuffer.isView(v)) return `<bytes ${Buffer.from(v.buffer, v.byteOffset, v.byteLength).toString('base64')}>`;
      const fields = v as Record<string, unknown>;
      return Object.keys(fields).sort().filter((key) => fields[key] !== undefined).map((key) => [key, plain(fields[key])]);
    } finally {
      seen.delete(v);
    }
  };
  return JSON.stringify(plain(value));
}
