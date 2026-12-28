import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fingerprint } from '../src/replay.ts';
import { record, Recording, ReplayError, trace, traceMethods } from '../src/index.ts';

/** A small agent whose calls are counted, so that a test can see what really ran. */
function setup() {
  const ran: string[] = [];
  const step = (name: string, options: object, body: (...args: any[]) => any): ((...args: any[]) => any) =>
    trace((...args: any[]) => (ran.push(name), body(...args)), { name, ...options });
  return { ran, step };
}

test('steps before the restart are restored, and the rest runs', async () => {
  const { ran, step } = setup();
  let price = 10;
  const look = step('look', { kind: 'retrieval' }, async () => ({ price }));
  const decide = step('decide', { kind: 'llm_call' }, async ({ price }) => price * 2);
  const agent = async () => (await decide(await look())) + 1;
  const recording = await record(agent);
  assert.equal(recording.result, 21);
  assert.deepEqual(recording.steps.map((s) => [s.name, s.kind, s.sideEffects]), [['look', 'retrieval', 'read'], ['decide', 'llm_call', 'none']]);

  price = 100;
  ran.length = 0;
  assert.equal((await recording.replay()).result, 21);
  assert.deepEqual(ran, []);
  const later = await recording.replay(1);
  assert.deepEqual([later.result, later.restored, ran], [21, 1, ['decide']]);
  assert.equal((await recording.replay(0)).result, 201);
});

test('a step can answer something else, or be asked something else', async () => {
  const { step } = setup();
  const ask = step('ask', { kind: 'llm_call' }, async (question: string) => question.toUpperCase());
  const agent = async (question: string) => `${await ask(question)}!`;
  const recording = await record(agent, 'why');
  assert.equal((await recording.replay(0, { output: 'because' })).result, 'because!');
  const replay = await recording.replay(0, { input: ['how'] });
  assert.deepEqual([replay.result, replay.calls[0].input], ['HOW!', ['how']]);
});

test('a write is never done again', async () => {
  const { ran, step } = setup();
  let amount = 5;
  const decide = step('decide', { kind: 'llm_call' }, async () => amount);
  const pay = step('pay', { sideEffects: 'write' }, async (sum: number) => `paid ${sum}`);
  let caught = 0;
  const agent = async () => {
    const sum = await decide();
    try {
      return await pay(sum);
    } catch {
      caught++;
      return 'gave up';
    }
  };
  const recording = await record(agent);
  ran.length = 0;

  const same = await recording.replay(0);
  assert.deepEqual([same.result, ran, same.calls.map((c) => c.how)], ['paid 5', ['decide'], ['ran', 'reused']]);
  amount = 7;
  const other = await recording.replay(0);
  assert.deepEqual([other.stoppedAt?.name, other.stoppedAt?.input, other.result, caught], ['pay', [7], undefined, 0]);
  const simulated = await recording.replay(0, {}, { simulate: { pay: (sum: number) => `would pay ${sum}` } });
  assert.equal(simulated.result, 'would pay 7');
  assert.ok(!ran.includes('pay'));
});

test('calls side by side keep their answers, whatever order they finish in', async () => {
  const { step } = setup();
  let slowest = 'a';
  const first = step('first', { kind: 'llm_call' }, async (name: string) => {
    await new Promise((resolve) => setTimeout(resolve, name === slowest ? 15 : 1));
    return `${name}1`;
  });
  const second = step('second', { kind: 'llm_call' }, async (text: string) => `${text}2`);
  const agent = () => Promise.all(['a', 'b', 'c'].map(async (name) => second(await first(name))));
  const recording = await record(agent);
  slowest = 'b';
  assert.deepEqual((await recording.replay()).result, ['a12', 'b12', 'c12']);
  for (const { index } of recording.steps) {
    const replay = await recording.replay(index);
    assert.deepEqual([replay.result, replay.changedInputs], [['a12', 'b12', 'c12'], []]);
  }
});

test('steps inside steps: the outer one runs when the restart lies in it', async () => {
  const { ran, step } = setup();
  const inner = step('inner', { kind: 'llm_call' }, async (n: number) => n + 1);
  const outer = step('outer', { kind: 'processing' }, async (n: number) => (await inner(n)) + (await inner(n + 10)));
  const agent = async () => (await outer(1)) + (await outer(2));
  const recording = await record(agent);
  assert.deepEqual(recording.steps.map((s) => s.name), ['outer', 'inner', 'inner', 'outer', 'inner', 'inner']);
  ran.length = 0;
  const replay = await recording.replay(4);
  assert.deepEqual([replay.result, ran, replay.restored], [recording.result, ['outer', 'inner', 'inner'], 1]);
});

test('errors are restored as errors', async () => {
  const { step } = setup();
  class Refused extends Error {}
  const search = step('search', { kind: 'retrieval' }, async () => {
    throw new Refused('no');
  });
  const agent = async () => search().catch((error: Error) => `${error instanceof Refused} ${error.message}`);
  const recording = await record(agent);
  assert.equal((await recording.replay()).result, 'true no');
  const broken = await record(async () => search());
  assert.ok(broken.error instanceof Refused);
});

test('functions that are not async stay that way', async () => {
  const add = trace((a: number, b: number) => a + b, { name: 'add', kind: 'processing' });
  assert.equal(add(1, 2), 3);
  const recording = await record(() => add(1, 2) * 2);
  assert.equal((await recording.replay()).result, 6);
  assert.equal((await recording.replay(0, { output: 10 })).result, 20);
});

test('random numbers between the steps are repeated up to the restart, and new after it', async () => {
  const { step } = setup();
  const note = step('note', { kind: 'processing' }, async (n: number) => n);
  const agent = async () => [await note(Math.random()), await note(Math.random()), await note(Math.random())];
  const recording = await record(agent);
  assert.deepEqual((await recording.replay()).result, recording.result);
  const replay = await recording.replay(1);
  assert.deepEqual([replay.result![0], replay.changedInputs], [recording.result![0], []]);
  assert.notEqual(replay.result![2], recording.result![2]);
  assert.notEqual(Math.random(), Math.random());
});

test('an agent that remembers the run before is reported', async () => {
  const { step } = setup();
  let runs = 0;
  const look = step('look', { kind: 'retrieval' }, async () => 1);
  const other = step('other', { kind: 'retrieval' }, async () => 2);
  const recording = await record(async () => (runs++ ? other() : look()));
  await assert.rejects(recording.replay(), (error: Error) => error instanceof ReplayError && /'other', which was not recorded/.test(error.message));
});

test('a stream has to be read inside the step', async () => {
  const { step } = setup();
  const ask = step('ask', { kind: 'llm_call' }, async () => ({ next: () => 1 }));
  const recording = await record(async () => (await ask()).next());
  await assert.rejects(recording.replay(), /cannot be copied. If it is a stream/);
  assert.throws(() => recording.save(), /cannot be copied or saved/);
});

test('a recording can be saved and loaded', async () => {
  const { ran, step } = setup();
  const look = step('look', { kind: 'retrieval' }, async () => new Map([['when', new Date(5)]]));
  const agent = async (name: string) => ({ name, when: (await look()).get('when') });
  const bytes = (await record(agent, 'x')).save();
  ran.length = 0;
  const loaded = Recording.load(bytes, agent);
  assert.deepEqual([(await loaded.replay()).result, ran], [{ name: 'x', when: new Date(5) }, []]);
});

test('methods of a client are traced in place and keep their object', async () => {
  class Chat {
    prefix = '> ';
    async create(body: { text: string }) {
      return this.prefix + body.text;
    }
  }
  const chat = traceMethods(new Chat(), { create: { kind: 'llm_call' } });
  const recording = await record(() => chat.create({ text: 'hi' }));
  assert.deepEqual([recording.result, recording.steps[0].name, recording.steps[0].kind], ['> hi', 'create', 'llm_call']);
});

test('the order of keys does not make two inputs different', () => {
  assert.equal(fingerprint({ a: 1, b: [undefined, 2n] }), fingerprint({ b: [undefined, 2n], a: 1 }));
  assert.notEqual(fingerprint(['a', 'b']), fingerprint(['b', 'a']));
  assert.notEqual(fingerprint(new Map([['a', 1]])), fingerprint(new Map([['a', 2]])));
});
