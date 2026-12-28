import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { DagResponse, RootCauseAttribution, SpanResponse } from '../src/types/api';
import { atMostPercent } from '../src/utils/format';
import { blameOf, buildVersions, describeVersion, noteFor, whyNoRewind } from '../src/utils/trace';
import { groupByStep, scaleOf } from '../src/utils/overview';
import { endingOf, fleetOf } from '../src/utils/voyage';

const T0 = Date.parse('2026-01-01T00:00:00Z');
const REPLAYED_AT = Date.parse('2026-01-02T09:30:00Z');

/** One step. `at` and `ms` are milliseconds after the start of the run. */
function step(id: string, at: number, ms: number, more: Partial<SpanResponse> = {}): SpanResponse {
  const started = new Date(T0 + at).toISOString();
  return {
    id, run_id: 'run', parent_span_id: null, name: id, kind: 'llm_call', status: 'completed', input_data: {},
    output_data: {}, error_message: null, latency_ms: ms, token_count: 0, model_name: null, metadata: {},
    started_at: started, created_at: started, updated_at: started, evaluations: [], ...more,
  };
}

const replayed = (id: string, at: number, ms: number, origin: string | null, more: Partial<SpanResponse> = {}) =>
  step(id, 0, ms, {
    started_at: new Date(REPLAYED_AT + at).toISOString(),
    rewind_group_id: 'g', origin_span_id: origin, metadata: { replay: 'ran', replayed_from: 'plan' }, ...more,
  });

function dag(spans: SpanResponse[], root_cause: Partial<RootCauseAttribution> | null = null): DagResponse {
  return { run: {} as DagResponse['run'], spans, root_span_ids: [], can_replay: false, links: [], root_cause: root_cause as RootCauseAttribution };
}

const RUN = [
  step('pipeline', 0, 1000),
  step('look', 0, 100, { parent_span_id: 'pipeline' }),
  step('plan', 100, 300, { parent_span_id: 'pipeline' }),
  step('search', 400, 200, { parent_span_id: 'pipeline' }),
  step('send', 600, 400, { parent_span_id: 'pipeline' }),
];

const REPLAY = [
  replayed('pipeline2', 0, 600, 'pipeline'), // restoring the steps before the restart took no time
  replayed('plan2', 0, 500, 'plan', { parent_span_id: 'pipeline2' }),
  replayed('lookup2', 500, 50, null, { parent_span_id: 'pipeline2' }),
];

const name = (span: SpanResponse) => span.name;
const ids = (version: { steps: { span: SpanResponse }[] }) => version.steps.map((s) => s.span.id);

test('a replay keeps what came before, and only shows what really happened after', () => {
  const [original, rewind] = buildVersions(dag([...RUN, ...REPLAY]));
  assert.deepEqual(ids(original), ['pipeline', 'look', 'plan', 'search', 'send']);
  // The agent took another path this time: no search and no send, but a new lookup.
  assert.deepEqual(ids(rewind), ['pipeline2', 'look', 'plan2', 'lookup2']);
  assert.equal(rewind.rewoundId, 'plan2');
  assert.deepEqual(rewind.steps.map((s) => s.parentId), [null, 'pipeline2', 'pipeline2', 'pipeline2']);
});

test('a replay made a day later is drawn on the clock of the original run', () => {
  const rewind = buildVersions(dag([...RUN, ...REPLAY]))[1];
  assert.equal(rewind.timing, 'measured');
  assert.deepEqual(rewind.steps.map((s) => [s.start, s.end]), [[0, 700], [0, 100], [100, 600], [600, 650]]);
});

test('a replay that stopped before a write says where', () => {
  const stopped = replayed('send2', 550, 0, 'send', { status: 'pending', metadata: { replay: 'stopped', replayed_from: 'plan' } });
  const rewind = buildVersions(dag([...RUN, ...REPLAY, stopped]))[1];
  assert.equal(describeVersion(rewind, name).headline, 'Ran again up to step\u00a05, send2');
});

const CAUSE = {
  method: 'replay' as const, span_id: 'plan', proven: true, confidence: 0.97, p_value: 0.004, fail_rate_redone: 0.2,
  fail_rate_kept: 1, replays: 31, belief: { plan: 0.97 }, restarts: { plan: [2, 12] as [number, number] }, path: ['plan'], explanation: 'From the SDK.', blocked_by: null,
};

test('a proven cause is the finding, even when the step itself looks fine', () => {
  const [version] = buildVersions(dag(RUN, CAUSE));
  assert.equal(version.origin?.span.id, 'plan');
  assert.equal(version.cause?.proven, true);
  const { headline } = describeVersion(version, name);
  assert.equal(headline, 'Step\u00a03, plan, decided this failure');
});

test('each step carries the replays that restarted there', () => {
  const [version, rewind] = buildVersions(dag([...RUN, ...REPLAY], CAUSE));
  assert.deepEqual(version.steps.map((s) => s.restarts), [null, null, { failed: 2, tried: 12 }, null, null]);
  assert.ok(rewind.steps.every((s) => s.restarts === null)); // they belong to the recorded run
});

test('blame is listed when several places share it, with the part from before the first step', () => {
  const parts = (blame?: Record<string, number>) =>
    blameOf(buildVersions(dag(RUN, { ...CAUSE, blame }))[0]).map((p) => [p.step?.span.id ?? null, Math.round(p.share * 100)]);
  assert.deepEqual(parts({ plan: 0.45, send: 0.35, look: 0.02 }), [[null, 18], ['plan', 45], ['send', 35]]);
  assert.deepEqual(parts({ plan: 0.95 }), []); // one step did it all, which the finding says already
  assert.deepEqual(parts(undefined), []);
});

test('causes stored before replays were counted still load', () => {
  const { restarts, ...older } = CAUSE;
  const [version] = buildVersions(dag(RUN, older));
  assert.ok(version.steps.every((s) => s.restarts === null));
});

test('an unproven cause is worded as likely', () => {
  const [version] = buildVersions(dag(RUN, { ...CAUSE, proven: false, confidence: 0.62 }));
  assert.deepEqual(describeVersion(version, name), {
    headline: 'Step\u00a03, plan, is the most likely cause',
    detail: 'It is 62% sure after 31 replays, but not proven.',
  });
});

test('replays that a write stopped say what to do next', () => {
  const [version] = buildVersions(dag(RUN, { ...CAUSE, span_id: null, proven: false, blocked_by: 'send' }));
  const { headline, detail } = describeVersion(version, name);
  assert.equal(headline, 'Replays could not settle this failure');
  assert.match(detail!, /stopped at send/);
});

test('a likely cause says what kept it from being proven', () => {
  const [version] = buildVersions(dag(RUN, { ...CAUSE, proven: false, blocked_by: 'send' }));
  const { headline, detail } = describeVersion(version, name);
  assert.equal(headline, 'Step\u00a03, plan, is the most likely cause');
  assert.match(detail ?? '', /stopped at send.*simulate/);
});

test('when no single step decides the failure, none is singled out', () => {
  const [version] = buildVersions(dag(RUN, { ...CAUSE, span_id: null, proven: false }));
  assert.equal(version.origin, null);
  assert.equal(describeVersion(version, name).headline, 'No single step decided this failure');
});

test('the cause belongs to the original run, not to a replay that changed that step', () => {
  const [original, rewind] = buildVersions(dag([...RUN, ...REPLAY], CAUSE));
  assert.ok(original.cause);
  assert.equal(rewind.cause, null);
  assert.equal(rewind.origin, null);
});

test('without replays the first failed check is still the place to start', () => {
  const [version] = buildVersions(dag([RUN[0], step('plan', 100, 5, { status: 'failed' })], { ...CAUSE, method: 'first_flag' }));
  assert.equal(version.cause, null);
  assert.equal(describeVersion(version, name).headline, 'Went wrong at step\u00a02, plan');
});

test('a chance reads as one sentence, also when it is tiny', () => {
  assert.equal(atMostPercent(0.013), 'at most 1.3%');
  assert.equal(atMostPercent(0.00002), 'less than 0.1%');
});

/** A moment of the run, to the microsecond, as the backend writes it. */
const micros = (us: number) => `2026-01-01T00:00:00.${String(us).padStart(6, '0')}Z`;

test('a tiny step at the very end of its parent is drawn inside it', () => {
  const [version] = buildVersions(dag([
    step('plan', 0, 61.3, { started_at: micros(951) }),
    step('book', 0, 0.01, { started_at: micros(62_209), parent_span_id: 'plan' }),
  ]));
  const [plan, book] = version.steps;
  assert.ok(book.end <= plan.end, `${book.end} is after ${plan.end}`);
  assert.notEqual(book.lane, plan.lane);
});

test('a replay keeps a step that ran in the same millisecond as the restart', () => {
  const rewind = buildVersions(dag([
    step('look', 0, 0.1, { started_at: micros(100) }),
    step('plan', 0, 5, { started_at: micros(300) }),
    replayed('plan2', 0, 5, 'plan'),
  ]))[1];
  assert.deepEqual(ids(rewind), ['look', 'plan2']);
});

test('a rewind is only offered when something can run it', () => {
  const [plan, again] = [RUN[2], REPLAY[1]];
  const run = (status: string, can_replay: boolean) => ({ ...dag(RUN), run: { status } as DagResponse['run'], can_replay });
  assert.equal(whyNoRewind(plan, run('completed', true)), null);
  assert.equal(whyNoRewind(plan, run('completed', false)), 'no agent');
  assert.equal(whyNoRewind(plan, run('running', true)), 'running');
  assert.equal(whyNoRewind(again, run('completed', true)), 'replay');
});

test('with a cause, a step says what happened when it was redone instead of "not checked"', () => {
  const [version] = buildVersions(dag(RUN, { ...CAUSE, restarts: { plan: [2, 12], search: [9, 9], send: [1, 1] } }));
  assert.deepEqual(version.steps.map((s) => noteFor(s, version)), [
    'No replay started here', 'No replay started here', 'Decided the failure', 'Failed 9 of 9', 'Failed 1 of 1',
  ]);
});

test('a proven cause that leaves many failures says that an earlier step may matter too', () => {
  const detail = (fail_rate_redone: number) => describeVersion(buildVersions(dag(RUN, { ...CAUSE, fail_rate_redone }))[0], name).detail;
  assert.match(detail(0.35)!, /still failed 35% of the time.*earlier step/);
  assert.doesNotMatch(detail(0.2)!, /earlier step/);
});

test('the first step has nothing before it to look at', () => {
  const first = { ...CAUSE, span_id: 'pipeline', fail_rate_redone: 0.5 };
  assert.doesNotMatch(describeVersion(buildVersions(dag(RUN, first))[0], name).detail!, /earlier step/);
});

const FOUND = { method: 'replay', span_id: 'plan', proven: true, restarts: { plan: [3, 20], search: [60, 60], send: [1, 200] } } as const;

test('a run with a cause ends on the reef, a run that passed ends at home', () => {
  const checked = RUN.map((s) => ({ ...s, effective_verdict: 'pass' as const }));
  assert.equal(endingOf(buildVersions(dag(RUN, FOUND as never))[0], 'failed'), 'lost');
  assert.equal(endingOf(buildVersions(dag(RUN))[0], 'failed'), 'lost');
  assert.equal(endingOf(buildVersions(dag(checked))[0], 'completed'), 'home');
  assert.equal(endingOf(buildVersions(dag(RUN))[0], 'completed'), 'open', 'nobody has said yet how it went');
});

test('a rewind is not lost only because the original run was', () => {
  const rewind = buildVersions(dag([...RUN, ...REPLAY]))[1];
  assert.equal(endingOf(rewind, 'failed'), 'open');
});

test('each replay is one ship, and a large number of them keeps its proportions', () => {
  const count = (failed: number, tried: number) => {
    const fleet = fleetOf({ failed, tried });
    return [fleet.filter((lost) => lost).length, fleet.length];
  };
  assert.deepEqual(count(3, 20), [3, 20]);
  assert.deepEqual(count(100, 200), [20, 40]);
  assert.deepEqual(count(1, 200), [1, 40], 'the one that failed must not vanish');
  assert.deepEqual(count(199, 200), [39, 40], 'nor the one that worked');
  assert.deepEqual(count(200, 200), [40, 40]);
});

test('examined runs are grouped by the step that decided them, and those without one come last', () => {
  const cause = (run_id: string, at: string | null, proven: boolean, confidence = 0.9) => ({ run_id, name: run_id, step: at, proven, confidence });
  const groups = groupByStep([
    cause('a', null, false), cause('b', null, false), cause('c', null, false),
    cause('d', 'plan', false, 0.6), cause('e', 'send', true), cause('f', 'send', false), cause('g', 'plan', false, 0.8), cause('h', 'plan', true),
  ]);
  assert.deepEqual(groups.map((g) => [g.step, g.causes.length, g.proven]), [['plan', 3, 1], ['send', 2, 1], [null, 3, 0]]);
  assert.deepEqual(groups[0].causes.map((c) => c.run_id), ['h', 'g', 'd']);
});

test('the scale of a survey holds zero and every interval', () => {
  const at = scaleOf([{ low: -0.1, high: 0.3 }, { low: 0.05, high: 0.2 }]);
  assert.deepEqual([at(-0.1), Math.round(at(0)), at(0.3)], [0, 25, 100]);
  assert.equal(scaleOf([])(0), 0);
});
