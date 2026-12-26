import { DagResponse, EvaluationPhase, SpanKind, SpanResponse } from '../types/api';
import { plural } from './format';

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
  /** `origin`: first step that did not pass. `after`: also did not pass, downstream of it. */
  role: 'origin' | 'after' | null;
}

export type Timing = 'measured' | 'stacked' | 'none';

export interface Version {
  /** Rewind group id, or `original`. */
  id: string;
  label: string;
  steps: Step[];
  origin: Step | null;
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
}

/**
 * A rewind adds new spans to the same run, tagged with a `rewind_group_id`.
 * Drawing them all together mixes several histories, so each group becomes
 * its own version: the version it was made from, with the redone steps swapped in.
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
    },
  ];

  const groups = new Map<string, SpanResponse[]>();
  for (const span of dag.spans) {
    if (!span.rewind_group_id) continue;
    groups.set(span.rewind_group_id, [...(groups.get(span.rewind_group_id) ?? []), span]);
  }

  for (const [groupId, group] of groups) {
    const origins = new Set(group.map((s) => s.origin_span_id));
    const target =
      group.find((s) => {
        const origin = s.origin_span_id ? byId.get(s.origin_span_id) : undefined;
        return !origin?.parent_span_id || !origins.has(origin.parent_span_id);
      }) ?? group[0];
    const base = drafts.find((d) => d.spans.some((s) => s.id === target.origin_span_id)) ?? drafts[0];

    const replacement = new Map<string, string>();
    const redone = group.filter((s) => {
      if (!s.origin_span_id || !base.parent.has(s.origin_span_id)) return false;
      replacement.set(s.origin_span_id, s.id);
      return true;
    });
    const spans = [...base.spans.filter((s) => !replacement.has(s.id)), ...redone];
    const parent = new Map<string, string | null>();
    for (const span of spans) {
      const before =
        span.rewind_group_id === groupId
          ? base.parent.get(span.origin_span_id!) ?? null
          : base.parent.get(span.id) ?? null;
      parent.set(span.id, before ? replacement.get(before) ?? before : null);
    }
    drafts.push({ id: groupId, spans, parent, rewoundId: target.id });
  }

  return drafts.map((draft, i) => layOut(draft, i === 0 ? 'Original' : `Rewind ${i}`, dag, byId));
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

  // Redone steps carry the clock time of the rewind, so use the time of the step they came from.
  const firstRecorded = (span: SpanResponse): SpanResponse => {
    let current = span;
    for (let i = 0; current.origin_span_id && byId.has(current.origin_span_id) && i < 100; i++) {
      current = byId.get(current.origin_span_id)!;
    }
    return current;
  };
  const startedAt = new Map(
    draft.spans.map((s) => {
      const iso = firstRecorded(s).started_at;
      return [s.id, iso ? Date.parse(iso) : NaN];
    }),
  );

  const measured = draft.spans.length > 0 && [...startedAt.values()].every((t) => Number.isFinite(t));
  const hasDurations = draft.spans.some((s) => s.latency_ms > 0);
  const timing: Timing = !hasDurations ? 'none' : measured ? 'measured' : 'stacked';
  const length = (s: SpanResponse) => (timing === 'none' ? 1 : Math.max(0, s.latency_ms));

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
    const isFree = (lane: number) => laneEnd[lane] === undefined || laneEnd[lane] <= from + 0.5;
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

  const attributed = dag.root_cause ? stepById.get(dag.root_cause.span_id) : undefined;
  const origin =
    attributed && isBad(attributed.tone)
      ? attributed
      : steps.find((s) => isBad(s.tone) && !hasBadBefore(s.span.id)) ?? null;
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
    rewoundId: draft.rewoundId,
    timing,
    total: steps.reduce((max, s) => Math.max(max, s.end), 0),
    lanes: Math.max(1, laneEnd.length),
    links,
  };
}

function listNumbers(numbers: number[]): string {
  if (numbers.length === 1) return `Step ${numbers[0]}`;
  if (numbers.length > 4) return `${numbers.length} later steps`;
  return `Steps ${numbers.slice(0, -1).join(', ')} and ${numbers[numbers.length - 1]}`;
}

/** The answer to "what happened in this run?", in one line and one follow-up. */
export function describeVersion(
  version: Version,
  nameOf: (span: SpanResponse) => string,
): { headline: string; detail: string | null } {
  const { steps, origin } = version;
  if (steps.length === 0) return { headline: 'No steps recorded yet', detail: 'Steps appear here once the agent sends them.' };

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
