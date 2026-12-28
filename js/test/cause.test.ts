import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { test } from 'node:test';
import { FathomClient, findCause, record, recordWith, trace } from '../src/index.ts';

/** Four model calls. The third one goes wrong most of the time in the recording, and rarely when it is asked again. */
function wobbly(guilty: number, again: number) {
  let recording = true;
  const think = trace(
    async (step: number, sofar: string) => {
      const isBad = step === guilty && (recording || Math.random() < again);
      return sofar + (isBad ? 'X' : '.');
    },
    { name: 'think', kind: 'llm_call' },
  );
  const agent = async () => {
    let text = '';
    for (let step = 0; step < 4; step++) text = await think(step, text);
    return text;
  };
  return { agent, done: () => (recording = false) };
}

test('the guilty step is found and proven', async () => {
  let found = 0;
  for (let i = 0; i < 20; i++) {
    const { agent, done } = wobbly(2, 0.1);
    const recording = await record(agent);
    done();
    const cause = await findCause(recording, (run) => run.result!.includes('X'), { parallel: 4 });
    if (cause.proven && cause.step!.index === 2) {
      found++;
      assert.ok(cause.pValue! <= 0.04 && cause.failRateKept === 1 && /decided the failure/.test(cause.explanation));
    }
    assert.ok(cause.replays <= 100);
  }
  assert.ok(found >= 16, `${found} of 20`);
});

test('a run that always fails again has no guilty step', async () => {
  const { agent, done } = wobbly(1, 1);
  const recording = await record(agent);
  done();
  const cause = await findCause(recording, (run) => run.result!.includes('X'));
  assert.deepEqual([cause.step, cause.proven], [null, false]);
  assert.match(cause.explanation, /always failed again/);
});

test('replays that stop at a write are explained', async () => {
  let n = 0;
  const think = trace(async () => n++, { name: 'think', kind: 'llm_call' });
  const send = trace(async (_: number) => 'sent', { name: 'send' });
  const recording = await record(async () => send(await think()));
  const cause = await findCause(recording, () => true);
  assert.equal(cause.blockedBy, 'send');
  assert.match(cause.explanation, /'send' may write/);
});

test('a model that cannot be reached is not blamed on the agent', async () => {
  let isDown = false;
  const think = trace(
    async () => {
      if (isDown) throw Object.assign(new Error('slow down'), { status: 429 });
      return 'bad';
    },
    { name: 'think', kind: 'llm_call' },
  );
  const recording = await record(async () => think());
  isDown = true;
  await assert.rejects(findCause(recording, (run) => run.result !== 'good'), /did not get through/);
  await assert.rejects(findCause(recording, () => false), /did not fail/);
});

test('the run and its cause reach the server, without secrets', async () => {
  const posts: [string, any][] = [];
  const server = createServer(async (request, response) => {
    let text = '';
    for await (const chunk of request) text += chunk;
    posts.push([request.url!, JSON.parse(text)]);
    assert.equal(request.headers.authorization, 'Bearer k');
    response.writeHead(204).end();
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const client = new FathomClient({ endpoint: `http://127.0.0.1:${(server.address() as any).port}/api/v1`, apiKey: 'k' });
  const think = trace(async (_: object) => ({ text: 'bad', usage: { total_tokens: 7 }, model: 'm' }), { name: 'think', kind: 'llm_call' });
  const recording = await recordWith({ client, name: 'Try' }, async () => (await think({ prompt: 'p', apiKey: 's3cret' })).text);
  client.publishCause(recording, await findCause(recording, () => true));
  await client.flush();
  server.close();

  assert.deepEqual(posts.map(([path]) => path.replace(recording.runId!, 'ID')), [
    '/api/v1/traces/runs', '/api/v1/traces/spans/batch', '/api/v1/traces/runs/ID/finish', '/api/v1/runs/ID/cause',
  ]);
  const [span] = posts[1][1].spans;
  assert.deepEqual([span.name, span.token_count, span.model_name, span.input_data], ['think', 7, 'm', { prompt: 'p', apiKey: '[hidden]' }]);
  assert.ok(!JSON.stringify(posts).includes('s3cret'));
  assert.deepEqual(Object.keys(posts[3][1].belief), [span.id]);
});

test('a server that is down does not disturb the agent', async () => {
  const client = new FathomClient({ endpoint: 'http://127.0.0.1:9' });
  const recording = await recordWith({ client }, async () => 1);
  assert.equal(recording.result, 1);
  await assert.rejects(client.flush());
});
