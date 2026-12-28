/** Sends runs and causes to the Fathom app. A server that is down never disturbs the agent. */

import type { Cause } from './cause.ts';
import type { Recording, Step } from './replay.ts';

const LONGEST = 50_000; // characters of one text
const SECRET = /^(api[-_]?key|authorization|password|secret|access[-_]?token|refresh[-_]?token|cookie)$/i;

export interface ClientOptions {
  endpoint?: string;
  /** The server's access key, if it has one. Read from FATHOM_API_KEY when left out. */
  apiKey?: string;
}

export class FathomClient {
  private readonly endpoint: string;
  private readonly headers: Record<string, string>;
  private queue: Promise<void> = Promise.resolve();
  private problem: unknown = null;

  constructor({ endpoint = 'http://localhost:8000/api/v1', apiKey = process.env.FATHOM_API_KEY }: ClientOptions = {}) {
    this.endpoint = endpoint.replace(/\/+$/, '');
    this.headers = { 'content-type': 'application/json', ...(apiKey ? { authorization: `Bearer ${apiKey}` } : {}) };
  }

  /** Shows a recording in the app. `recordWith({ client }, ...)` does this by itself. */
  publishRun(recording: Recording<any>, name: string) {
    const runId = (recording.runId ??= crypto.randomUUID());
    this.post('/traces/runs', { id: runId, name: name.slice(0, 255), metadata: { sdk: 'javascript' } });
    const spans = recording.steps.map((step) => spanOf(step, runId));
    for (let i = 0; i < spans.length; i += 100) this.post('/traces/spans/batch', { spans: spans.slice(i, i + 100) });
    this.post(`/traces/runs/${runId}/finish`, { status: recording.error === undefined ? 'completed' : 'failed' });
  }

  /** Shows the outcome of `findCause` on the recorded run. */
  publishCause(recording: Recording<any>, cause: Cause) {
    if (!recording.runId) throw new Error('publish the run first, or record it with recordWith({ client }, ...)');
    const byId = <V>(values: Map<number, V>) => Object.fromEntries([...values].map(([index, value]) => [recording.steps[index].id, value]));
    this.post(`/runs/${recording.runId}/cause`, {
      span_id: cause.step?.id ?? null,
      proven: cause.proven,
      confidence: cause.confidence,
      p_value: cause.pValue,
      fail_rate_redone: cause.failRateRedone,
      fail_rate_kept: cause.failRateKept,
      replays: cause.replays,
      blocked_by: cause.blockedBy,
      explanation: cause.explanation,
      restarts: byId(cause.restarts),
      belief: byId(cause.belief),
      blame: byId(cause.blame),
    });
  }

  /** Waits until everything is sent. Rejects if something could not be. Call it before the program ends. */
  async flush() {
    await this.queue;
    const { problem } = this;
    this.problem = null;
    if (problem) throw problem;
  }

  private post(path: string, body: unknown) {
    const text = JSON.stringify(body);
    this.queue = this.queue.then(async () => {
      try {
        const response = await fetch(this.endpoint + path, { method: 'POST', headers: this.headers, body: text, signal: AbortSignal.timeout(10_000) });
        if (!response.ok) throw new Error(`Fathom refused ${path} (${response.status}): ${(await response.text()).slice(0, 300)}`);
      } catch (error) {
        this.problem ??= error;
      }
    });
  }
}

function spanOf(step: Step, runId: string) {
  const [only] = step.input;
  const output = shown(step.output);
  const usage = (step.output as any)?.usage;
  const tokens = usage?.total_tokens ?? usage?.totalTokens ?? Number(usage?.input_tokens ?? 0) + Number(usage?.output_tokens ?? 0);
  return {
    id: step.id,
    run_id: runId,
    parent_span_id: step.parent,
    name: step.name,
    kind: step.kind,
    status: step.hasError ? 'failed' : 'completed',
    input_data: step.input.length === 1 && isRecord(only) ? shown(only) : Object.fromEntries(step.input.map((value, i) => [`argument ${i + 1}`, shown(value)])),
    output_data: isRecord(output) ? output : { result: output },
    error_message: step.hasError ? String((step.error as Error)?.stack ?? step.error).slice(0, LONGEST) : null,
    latency_ms: Math.round(step.latencyMs * 100) / 100,
    token_count: Number.isFinite(tokens) ? tokens : 0,
    model_name: step.model ?? (typeof (step.output as any)?.model === 'string' ? (step.output as any).model : null),
    metadata: {},
    side_effects: step.sideEffects,
    started_at: new Date(step.startedAt).toISOString(),
    ended_at: new Date(step.startedAt + step.latencyMs).toISOString(),
  };
}

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);

/** Plain JSON, without fields that are named like secrets. */
function shown(value: unknown, depth = 0): unknown {
  if (typeof value === 'string') return value.length > LONGEST ? `${value.slice(0, LONGEST)} [cut]` : value;
  if (value === undefined || value === null) return null;
  if (typeof value === 'bigint' || typeof value === 'function' || typeof value === 'symbol') return String(value).slice(0, 200);
  if (typeof value !== 'object') return value;
  if (depth > 20) return '[cut]';
  if (value instanceof Date) return value.toISOString();
  if (value instanceof Map) return shown(Object.fromEntries([...value].map(([k, v]) => [String(k), v])), depth);
  if (value instanceof Set) return shown([...value], depth);
  if (ArrayBuffer.isView(value) || value instanceof ArrayBuffer) return `[${value.byteLength} bytes]`;
  if (Array.isArray(value)) return value.map((item) => shown(item, depth + 1));
  return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, SECRET.test(key) ? '[hidden]' : shown(item, depth + 1)]));
}
