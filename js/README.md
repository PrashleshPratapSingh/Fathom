# Fathom for JavaScript and TypeScript

Your AI agent failed. Fathom runs it again from different steps and tells you which step decided the failure, with a test
that is wrong at most 5% of the time. Node 20 or newer, no dependencies.

```bash
# from a copy of this repository, until the first release is out
cd js && npm install && npm pack
cd ../../your-project && npm install ../Fathom/js/fathom-replay-0.3.0.tgz
```

```ts
import { findCause, record, trace } from 'fathom-replay';

const plan = trace(askModel, { name: 'plan', kind: 'llm_call' });
const search = trace(searchOrders, { kind: 'retrieval' });
const refund = trace(payBack, { name: 'refund', sideEffects: 'write' }); // never carried out during a replay

const agent = async (order: string) => refund(await plan(await search(order)));

const recording = await record(agent, 'order A1');
if (recording.result !== 'refunded') {
  const cause = await findCause(recording, (run) => run.result !== 'refunded', { parallel: 4 });
  console.log(cause.explanation);
}
```

**Vercel AI SDK.** Wrap the model and the tools where the agent uses them. Streamed answers work too.

```ts
generateText({ model: traceModel(openai('gpt-5')), tools: traceTools({ search, refund }, { search: 'read' }), prompt });
```

**Other clients.** `traceMethods(openai.chat.completions, { create: { kind: 'llm_call' } })` marks methods in place.

**What if?** `recording.replay(2, { output: 'another plan' })` continues as if step 2 had said that.

**In the app.** Start the [Fathom server](https://github.com/abhishektiwari8626-ctrl/Fathom), then:

```ts
const client = new FathomClient();
const recording = await recordWith({ client, name: 'Refund A1' }, agent, 'order A1');
client.publishCause(recording, await findCause(recording, failed));
await client.flush();
```

## What to know

- Everything the agent asks the outside world has to happen in a traced step. Code between the steps runs again.
- A step without `sideEffects` counts as a possible write, unless it is a model call or a retrieval. Say `'read'` if it only reads.
- Create an agent that remembers things inside the recorded function, so that every replay starts fresh.
- Read a stream to the end inside the step. `traceModel` does that for you.

The Python version also shares blame between steps, surveys many failures, suggests and proves fixes and checks pull requests.
The search and the proof are the same, and the tests hold both versions against the same numbers.
