/**
 * Connects the Vercel AI SDK.
 *
 *     const agent = (question: string) =>
 *       generateText({ model: traceModel(openai('gpt-5')), tools: traceTools({ search, refund }, { search: 'read' }), prompt: question });
 */

import { type SideEffects, trace } from './replay.ts';

/** A language model of the AI SDK whose calls are steps, also when their answers are streamed. */
export function traceModel<M extends object>(model: M): M {
  const source = model as any;
  const options = { name: 'model', kind: 'llm_call', model: source.modelId } as const;
  // What a replay compares is the prompt. The rest may hold signals and functions that never look the same.
  const seen = ({ prompt, tools, toolChoice }: any) => ({ prompt, tools, toolChoice });

  return new Proxy(source, {
    get(target, key) {
      if (key === 'doGenerate') {
        return (call: any) => trace((_: unknown) => target.doGenerate(call).then(({ request, response, ...rest }: any) => ({ ...rest, response: plain(response) })), options)(seen(call));
      }
      if (key === 'doStream') {
        return async (call: any) => {
          const read = async (_: unknown) => {
            const { stream } = await target.doStream(call);
            const parts: unknown[] = [];
            for await (const part of stream) parts.push(part);
            return { parts };
          };
          const { parts } = await trace(read, options)(seen(call));
          return { stream: (ReadableStream as any).from(parts) };
        };
      }
      const value = Reflect.get(target, key, target);
      return typeof value === 'function' ? value.bind(target) : value;
    },
  });
}

const plain = (response: any) => response && { id: response.id, modelId: response.modelId, timestamp: response.timestamp };

/** Tools of the AI SDK whose calls are steps. Say which ones only read; the others are never run again by a replay. */
export function traceTools<T extends Record<string, any>>(tools: T, sideEffects: { [K in keyof T]?: SideEffects } = {}): T {
  return Object.fromEntries(
    Object.entries(tools).map(([name, tool]) => {
      if (typeof tool.execute !== 'function') return [name, tool];
      const execute = (input: unknown, context: unknown) =>
        trace((given: unknown) => tool.execute(given, context), { name, kind: 'tool_call', sideEffects: sideEffects[name] })(input);
      return [name, { ...tool, execute }];
    }),
  ) as T;
}
