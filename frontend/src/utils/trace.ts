import { DagResponse, EvaluationPhase, RootCauseAttribution, SpanKind, SpanResponse } from '../types/api';
import { asPercent, plural } from './format';

export type Tone = 'pass' | 'warning' | 'failure' | 'unchecked' | 'running' | 'held';

export interface Step {
  span: SpanResponse;
  /** Position in time order, from 1. */
  number: number;
  /** Parent inside this version (a rewound parent replaces the original one). */
  parentId: string | null;
  start: number;
  end: number;
  lane: number;
  tone: Tone;
  /** `origin`: the cause that replays found, or else the first step that did not pass. `after`: did not pass, downstream of it. */
  role: 'origin' | 'after' | null;
  /** How replays that restarted at this step ended, if there were any. */
  restarts: { failed: number; tried: number } | null;
}

export type Timing = 'measured' | 'stacked' | 'none';

export interface Version {
  /** Rewind group id, or `original`. */
  id: string;
  label: string;
  steps: Step[];
  origin: Step | null;
  /** What replays of this version showed, if any were made. */
  cause: RootCauseAttribution | null;
  /** The step whose input was edited to make this version. */
  rewoundId: string | null;
  timing: Timing;
  total: number;
  lanes: number;
  links: { from: string; to: string }[];
}

export const KIND_LABEL: Record<SpanKind, string> = {
  llm_call: 'Model call',
  tool_call: 'Tool call',
  retrieval: 'Retrieval',
  processing: 'Processing',
  agent_decision: 'Decision',
};

export const TONE_LABEL: Record<Tone, string> = {
  pass: 'Passed',
  warning: 'Warning',
  failure: 'Failed',
  unchecked: 'Not checked',
  running: 'Running',
  held: 'On hold',
};

export function toneOf(span: SpanResponse): Tone {
  if (span.status === 'failed') return 'failure';
  if (span.status === 'pending' || span.status === 'skipped' || span.status === 'cancelled') return 'held';
  if (span.status === 'running') return 'running';
  switch (span.effective_verdict) {
    case 'pass':
      return 'pass';
    case 'warning':
      return 'warning';
    case 'failure':
      return 'failure';
    default:
      return 'unchecked';
  }
}

const isBad = (tone: Tone) => tone === 'failure' || tone === 'warning';

export function evaluationOf(span: SpanResponse, phase: EvaluationPhase) {
  // A step can be checked more than once; the newest result counts.
  return span.evaluations
    .filter((e) => e.phase === phase)
    .sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
}

/** One plain sentence or two about how the step went. */
export function explanationOf(span: SpanResponse): string | null {
  const summary = evaluationOf(span, 'judge_llm')?.summary;
  if (summary) return summary.replace(/^(failure|warning|pass)\s*:\s*/i, '');
  if (span.error_message) return span.error_message.trim().split('\n').pop() ?? null;
  return null;
}

interface Draft {
  id: string;
  spans: SpanResponse[];
  parent: Map<string, string | null>;
  rewoundId: string | null;
  /** Start and length of replayed steps on the clock of the original run. */
  clock: Map<string, { start: number; length: number }>;
}

/** Milliseconds, with the microseconds that `Date` cuts off. Several steps can start within one millisecond. */
const startOf = (span: SpanResponse) =>
  span.started_at ? Date.parse(span.started_at) + Number(`0.${/\.\d{3}(\d+)/.exec(span.started_at)?.[1] ?? 0}`) : NaN;

/**
 * A replay adds new spans to the same run, tagged with a `rewind_group_id`. Each one becomes its own
 * version: the original steps from before the restart, then the steps that really happened this time.
 */
export function buildVersions(dag: DagResponse): Version[] {
  const byId = new Map(dag.spans.map((s) => [s.id, s]));
  const originals = dag.spans.filter((s) => !s.rewind_group_id);
  const drafts: Draft[] = [
    {
      id: 'original',
      spans: originals,
      parent: new Map(originals.map((s) => [s.id, s.parent_span_id])),
      rewoundId: null,
      clock: new Map(),
    },
  ];

  const groups = new Map<string, SpanResponse[]>();
  for (const span of dag.spans) {
    if (!span.rewind_group_id) continue;
    groups.set(span.rewind_group_id, [...(groups.get(span.rewind_group_id) ?? []), span]);
  }
  for (const [id, group] of groups) drafts.push(draftReplay(id, group, originals, byId));

  return drafts.map((draft, i) => layOut(draft, i === 0 ? 'Original' : `Rewind ${i}`, dag, byId));
}

function draftReplay(id: string, group: SpanResponse[], originals: SpanResponse[], byId: Map<string, SpanResponse>): Draft {
  const rewound = group.find((s) => s.origin_span_id && s.origin_span_id === s.metadata?.replayed_from) ?? group[0];
  const from = byId.get(rewound.origin_span_id ?? '');
  const restart = from ? startOf(from) : NaN;
  const replacement = new Map(group.flatMap((s) => (s.origin_span_id ? [[s.origin_span_id, s.id] as const] : [])));
  const kept = originals.filter((s) => !replacement.has(s.id) && startOf(s) < restart);

  const inGroup = new Set(group.map((s) => s.id));
  const parentOf = (span: SpanResponse) => {
    if (span.parent_span_id && inGroup.has(span.parent_span_id)) return span.parent_span_id;
    const original = span.rewind_group_id ? byId.get(span.origin_span_id ?? '') : span;
    const parent = original?.parent_span_id;
    return parent ? replacement.get(parent) ?? parent : null;
  };
  const spans = [...kept, ...group];

  // Calls that were already open at the restart began in the original run.
  const open = new Set<string>();
  const inGroupById = new Map(group.map((s) => [s.id, s]));
  for (let s = inGroupById.get(rewound.parent_span_id ?? ''); s && !open.has(s.id); s = inGroupById.get(s.parent_span_id ?? '')) {
    open.add(s.id);
  }

  const shift = restart - startOf(rewound);
  const clock: Draft['clock'] = new Map();
  for (const span of group) {
    const origin = byId.get(span.origin_span_id ?? '');
    const start = open.has(span.id) && origin ? startOf(origin) : startOf(span) + shift;
    clock.set(span.id, { start, length: Math.max(0, startOf(span) + shift + span.latency_ms - start) });
  }
  return { id, spans, parent: new Map(spans.map((s) => [s.id, parentOf(s)])), rewoundId: rewound.id, clock };
}

function layOut(draft: Draft, label: string, dag: DagResponse, byId: Map<string, SpanResponse>): Version {
  const ids = new Set(draft.spans.map((s) => s.id));
  const parentOf = (id: string) => {
    const parent = draft.parent.get(id) ?? null;
    return parent && ids.has(parent) && parent !== id ? parent : null;
  };

  const links = dag.links
    .filter((l) => ids.has(l.from_span_id) && ids.has(l.to_span_id))
    .map((l) => ({ from: l.from_span_id, to: l.to_span_id }));
  const before = new Map<string, string[]>();
  for (const { id } of draft.spans) {
    const parent = parentOf(id);
    before.set(id, parent ? [parent] : []);
  }
  for (const link of links) before.get(link.to)!.push(link.from);

  const startedAt = new Map(draft.spans.map((s) => [s.id, draft.clock.get(s.id)?.start ?? startOf(s)]));
  const measured = draft.spans.length > 0 && [...startedAt.values()].every((t) => Number.isFinite(t));
  const hasDurations = draft.spans.some((s) => s.latency_ms > 0);
  const timing: Timing = !hasDurations ? 'none' : measured ? 'measured' : 'stacked';
  const length = (s: SpanResponse) => {
    if (timing === 'none') return 1;
    return Math.max(0, (timing === 'measured' ? draft.clock.get(s.id)?.length : undefined) ?? s.latency_ms);
  };

  const start = new Map<string, number>();
  const depth = new Map<string, number>();
  const visit = (id: string, trail: Set<string>): void => {
    if (start.has(id)) return;
    trail.add(id);
    let at = 0;
    let level = 0;
    for (const source of before.get(id) ?? []) {
      if (trail.has(source)) continue;
      visit(source, trail);
      const span = byId.get(source)!;
      at = Math.max(at, start.get(source)! + length(span));
      level = Math.max(level, depth.get(source)! + 1);
    }
    trail.delete(id);
    start.set(id, at);
    depth.set(id, level);
  };
  draft.spans.forEach((s) => visit(s.id, new Set()));
  if (timing === 'measured') {
    const first = draft.spans.reduce((min, s) => Math.min(min, startedAt.get(s.id)!), Infinity);
    draft.spans.forEach((s) => start.set(s.id, startedAt.get(s.id)! - first));
  }

  const ordered = [...draft.spans].sort(
    (a, b) =>
      start.get(a.id)! - start.get(b.id)! ||
      depth.get(a.id)! - depth.get(b.id)! ||
      a.created_at.localeCompare(b.created_at),
  );

  // Steps that overlap in time sit side by side; a follow-up stays in its parent's lane.
  const laneEnd: number[] = [];
  const laneOf = new Map<string, number>();
  const steps: Step[] = ordered.map((span, i) => {
    const from = start.get(span.id)!;
    const to = from + length(span);
    // Measured times are off by a little, so a small overlap is a follow-up, unless the step also ends inside.
    const isFree = (lane: number) => {
      const end = laneEnd[lane];
      return end === undefined || end <= from || (end <= from + 0.5 && end < to);
    };
    const parent = parentOf(span.id);
    let lane = parent ? laneOf.get(parent) ?? 0 : 0;
    while (!isFree(lane)) lane++;
    laneEnd[lane] = to;
    laneOf.set(span.id, lane);
    return {
      span,
      number: i + 1,
      parentId: parent,
      start: from,
      end: to,
      lane,
      tone: toneOf(span),
      role: null,
      restarts: null,
    };
  });

  const stepById = new Map(steps.map((s) => [s.span.id, s]));
  const hasBadBefore = (id: string, target?: string) => {
    const seen = new Set<string>([id]);
    const queue = [...(before.get(id) ?? [])];
    while (queue.length) {
      const next = queue.pop()!;
      if (seen.has(next)) continue;
      seen.add(next);
      if (target ? next === target : isBad(stepById.get(next)!.tone)) return true;
      queue.push(...(before.get(next) ?? []));
    }
    return false;
  };

  const cause = draft.id === 'original' && dag.root_cause?.method === 'replay' ? dag.root_cause : null;
  for (const step of cause ? steps : []) {
    const [failed, tried] = cause!.restarts?.[step.span.id] ?? [0, 0];
    if (tried) step.restarts = { failed, tried };
  }
  const attributed = stepById.get(dag.root_cause?.span_id ?? '');
  const firstBad = attributed && isBad(attributed.tone) ? attributed : steps.find((s) => isBad(s.tone) && !hasBadBefore(s.span.id));
  const origin = (cause ? attributed : firstBad) ?? null;
  if (origin) {
    origin.role = 'origin';
    for (const step of steps) {
      if (step !== origin && isBad(step.tone) && hasBadBefore(step.span.id, origin.span.id)) step.role = 'after';
    }
  }

  return {
    id: draft.id,
    label,
    steps,
    origin,
    cause,
    rewoundId: draft.rewoundId,
    timing,
    total: steps.reduce((max, s) => Math.max(max, s.end), 0),
    lanes: Math.max(1, laneEnd.length),
    links,
  };
}

/** Smaller parts than this are within the noise of a few dozen replays. */
const WORTH_NAMING = 0.1;

/** Where the chance of failing came from: before the first step (no step), and at each step that raised it. Empty unless it is shared. */
export function blameOf({ steps, cause }: Version): { step: Step | null; share: number }[] {
  if (!cause?.blame || !Object.keys(cause.blame).length) return [];
  const raised = steps.map((step) => ({ step, share: cause.blame![step.span.id] ?? 0 }));
  const before = Math.max(0, 1 - raised.reduce((sum, { share }) => sum + share, 0));
  const parts = [{ step: null, share: before }, ...raised].filter(({ share }) => share >= WORTH_NAMING);
  return parts.length > 1 ? parts : [];
}

function listNumbers(numbers: number[]): string {
  if (numbers.length === 1) return `Step ${numbers[0]}`;
  if (numbers.length > 4) return `${numbers.length} later steps`;
  return `Steps ${numbers.slice(0, -1).join(', ')} and ${numbers[numbers.length - 1]}`;
}

export type NoRewind = 'replay' | 'running' | 'no agent';

/** Why a step cannot be rewound now, or null if it can. */
export function whyNoRewind(span: SpanResponse, dag: DagResponse): NoRewind | null {
  if (span.rewind_group_id) return 'replay'; // only the recorded run can be restored
  if (dag.run.status === 'running') return 'running';
  return dag.can_replay ? null : 'no agent';
}

/** Draw the origin as the failure itself, or only as something to look at. */
export function isDecisive(step: Step, version: Version): boolean {
  return step.role === 'origin' && (version.cause ? version.cause.proven : step.tone === 'failure');
}

/** How a step went, in a few words. */
export function noteFor(step: Step, { origin, cause }: Version): string {
  if (step.role === 'origin' && cause) return cause.proven ? 'Decided the failure' : 'Most likely cause, not proven';
  if (step.role === 'origin') return step.tone === 'failure' ? 'Went wrong here first' : 'First warning';
  if (step.role === 'after') return `${TONE_LABEL[step.tone]}, after step ${origin!.number}`;
  // Once replays have looked for the cause, what they showed matters more than checks that nobody asked for.
  if (cause && step.tone === 'unchecked') return step.restarts ? `Failed ${step.restarts.failed} of ${step.restarts.tried}` : 'No replay started here';
  return TONE_LABEL[step.tone];
}

/** A guilty step that still fails this often once it is redone hints at a second one. Same limit as in the SDK. */
const STILL_FAILS = 0.3;

/** The answer to "what happened in this run?", in one line and one follow-up. */
export function describeVersion(
  version: Version,
  nameOf: (span: SpanResponse) => string,
): { headline: string; detail: string | null } {
  const { steps, origin, cause } = version;
  if (steps.length === 0) return { headline: 'No steps recorded yet', detail: 'Steps appear here once the agent sends them.' };

  if (cause) {
    const blocked =
      cause.blocked_by &&
      `Replays stopped at ${cause.blocked_by}, because it would change something for real. Pass a stand-in for it with simulate, then search again.`;
    if (origin && cause.proven) {
      return {
        headline: `Step\u00a0${origin.number}, ${nameOf(origin.span)}, decided this failure`,
        detail:
          `Proven by running the agent again ${plural(cause.replays, 'time')}.` +
          (origin.number > 1 && (cause.fail_rate_redone ?? 0) >= STILL_FAILS
            ? ` With step ${origin.number} redone, the run still failed ${asPercent(cause.fail_rate_redone!)} of the time, so an earlier step may matter too.`
            : ''),
      };
    }
    if (origin) {
      return {
        headline: `Step\u00a0${origin.number}, ${nameOf(origin.span)}, is the most likely cause`,
        detail: `It is ${asPercent(cause.confidence ?? 0)} sure after ${plural(cause.replays, 'replay')}, but not proven.${blocked ? ` ${blocked}` : ''}`,
      };
    }
    if (blocked) return { headline: 'Replays could not settle this failure', detail: blocked };
    return { headline: 'No single step decided this failure', detail: cause.explanation };
  }

  if (origin) {
    const after = steps.filter((s) => s.role === 'after').map((s) => s.number);
    const followUp = after.length ? ` ${listNumbers(after)} did not pass after it.` : '';
    return {
      headline:
        origin.tone === 'failure'
          ? `Went wrong at step\u00a0${origin.number}, ${nameOf(origin.span)}`
          : `Look at step\u00a0${origin.number}, ${nameOf(origin.span)}`,
      detail: `This is the earliest step that did not pass its checks, so start here.${followUp}`,
    };
  }

  const stopped = steps.find((s) => s.span.metadata?.replay === 'stopped');
  if (stopped) {
    return {
      headline: `Ran again up to step\u00a0${stopped.number}, ${nameOf(stopped.span)}`,
      detail: 'That step would change something for real, so it was not carried out.',
    };
  }

  const count = (tone: Tone) => steps.filter((s) => s.tone === tone).length;
  if (count('running')) {
    return { headline: `Running, ${plural(steps.length, 'step')} so far`, detail: null };
  }
  if (count('pass') === steps.length) {
    return { headline: steps.length === 1 ? 'The only step passed its checks' : `All ${steps.length} steps passed their checks`, detail: null };
  }
  if (count('unchecked') === steps.length) {
    return {
      headline: `${plural(steps.length, 'step')} recorded, not checked yet`,
      detail: 'Check the steps to find out whether any of them went wrong.',
    };
  }
  const rest = [
    count('held') && `${count('held')} on hold`,
    count('unchecked') && `${count('unchecked')} not checked`,
  ].filter(Boolean);
  return { headline: `${count('pass')} of ${steps.length} steps passed, ${rest.join(', ')}`, detail: null };
}
