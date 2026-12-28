import assert from 'node:assert/strict';
import { test } from 'node:test';
import { generateText, stepCountIs, streamText, tool } from 'ai';
import { convertArrayToReadableStream, MockLanguageModelV3 } from 'ai/test';
import { z } from 'zod';
import { record, traceModel, traceTools } from '../src/index.ts';

const usage = { inputTokens: { total: 3 }, outputTokens: { total: 4 } } as any;
const finishReason = (unified: string) => ({ unified, raw: undefined }) as any;

/** Asks for the weather, then answers with what the tool said. */
function agentWith(calls: string[]) {
  const model = new MockLanguageModelV3({
    doGenerate: async ({ prompt }: any) => {
      calls.push('model');
      const last = prompt.at(-1);
      return last.role === 'tool'
        ? { content: [{ type: 'text', text: `It is ${last.content[0].output.value.degrees} degrees` }], finishReason: finishReason('stop'), usage, warnings: [] }
        : { content: [{ type: 'tool-call', toolCallId: '1', toolName: 'weather', input: '{"city":"Oslo"}' }], finishReason: finishReason('tool-calls'), usage, warnings: [] };
    },
  });
  const weather = tool({
    description: 'The weather',
    inputSchema: z.object({ city: z.string() }),
    execute: async () => (calls.push('weather'), { degrees: 7 }),
  });
  return async (prompt: string) =>
    (await generateText({ model: traceModel(model), tools: traceTools({ weather }, { weather: 'read' }), stopWhen: stepCountIs(5), prompt })).text;
}

test('an agent of the AI SDK is recorded and restored', async () => {
  const calls: string[] = [];
  const recording = await record(agentWith(calls), 'How warm is it?');
  assert.equal(recording.error, undefined);
  assert.equal(recording.result, 'It is 7 degrees');
  assert.deepEqual(recording.steps.map((s) => [s.name, s.kind, s.sideEffects]), [
    ['model', 'llm_call', 'none'], ['weather', 'tool_call', 'read'], ['model', 'llm_call', 'none'],
  ]);
  calls.length = 0;
  const replay = await recording.replay();
  assert.deepEqual([replay.result, calls, replay.changedInputs], ['It is 7 degrees', [], []]);
  assert.equal((await recording.replay(1, { output: { degrees: 30 } })).result, 'It is 30 degrees');
  assert.deepEqual(calls, ['model']);
});

test('streamed answers are restored as streams', async () => {
  let calls = 0;
  const model = new MockLanguageModelV3({
    doStream: async () => {
      calls++;
      return {
        stream: convertArrayToReadableStream([
          { type: 'text-start', id: '1' }, { type: 'text-delta', id: '1', delta: 'Hel' }, { type: 'text-delta', id: '1', delta: 'lo' },
          { type: 'text-end', id: '1' }, { type: 'finish', finishReason: finishReason('stop'), usage },
        ] as any[]),
      };
    },
  });
  const agent = async () => {
    let text = '';
    for await (const part of streamText({ model: traceModel(model), prompt: 'Hi' }).textStream) text += part;
    return text;
  };
  const recording = await record(agent);
  assert.deepEqual([recording.result, (await recording.replay()).result, calls], ['Hello', 'Hello', 1]);
});
