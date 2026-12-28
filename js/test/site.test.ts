// The website carries a small copy of the search. It must decide exactly like the real one.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { Bet, StepSearch } from '../src/search.ts';

const page = readFileSync(new URL('../../site/index.html', import.meta.url), 'utf8');
const copy = new Function(`${/const \{ StepSearch, Bet \} = .*/.exec(page)![0]}; return { StepSearch, Bet }`)() as { StepSearch: typeof StepSearch; Bet: typeof Bet };

test('the search on the website asks for the same replays and names the same step', () => {
  for (const guilty of [0, 3, 7, null]) {
    const costs = Array.from({ length: 9 }, (_, i) => 10 - i);
    const [real, small] = [new StepSearch(9, { costs }), new copy.StepSearch(9, { costs })];
    for (let n = 0; n < 60 && !real.isSettled(0.95); n++) {
      const step = real.nextProbe();
      assert.equal(small.nextProbe(), step);
      const failed = guilty === null || step > guilty || n % 5 === 0;
      real.update(step, failed);
      small.update(step, failed);
      assert.deepEqual(small.posterior(), real.posterior());
    }
    assert.deepEqual(small.best(), real.best());
  }
});

test('the proof on the website is the same', () => {
  const [real, small] = [new Bet(0.2, 0.8), new copy.Bet(0.2, 0.8)];
  for (const [redone, kept] of [[false, true], [true, true], [false, true], [false, false], [false, true]]) {
    real.add(redone, kept);
    small.add(redone, kept);
    assert.equal(small.pValue, real.pValue);
  }
});
