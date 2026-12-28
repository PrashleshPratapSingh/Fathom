import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { Bet, pairsThatCanProve, StepSearch } from '../src/search.ts';

const cases = JSON.parse(readFileSync(new URL('./search-cases.json', import.meta.url), 'utf8'));
const near = (a: number, b: number) => assert.ok(Math.abs(a - b) < 1e-9, `${a} is not ${b}`);

test('the search gives the same numbers as the Python version', () => {
  for (const { steps, options, replays, posterior, next, blame, rates, settled } of cases.searches) {
    const search = new StepSearch(steps, options);
    for (const [step, failed] of replays) search.update(step, failed);
    search.posterior().forEach((chance, i) => near(chance, posterior[i]));
    assert.deepEqual(search.nextProbes(next.length), next);
    [...search.blame().values()].forEach((part, i) => near(part, blame[i]));
    search.rates(search.allowed[0]).forEach((r, i) => near(r, rates[i]));
    assert.equal(search.isSettled(0.95), settled);
  }
});

test('the proof gives the same numbers as the Python version', () => {
  for (const { expected, pairs, p_value, hopeless } of cases.bets) {
    const bet = new Bet(expected[0], expected[1]);
    for (const [redone, kept] of pairs) bet.add(redone, kept);
    near(bet.pValue, p_value);
    assert.equal(bet.isHopeless, hopeless);
  }
  assert.equal(pairsThatCanProve(0.04), cases.pairs_that_can_prove);
});
