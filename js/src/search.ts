/**
 * Find the step that decided a failure from as few replays as possible, and prove it.
 *
 * The same method as `fathom_sdk/search.py`, which explains it. `test/search-cases.json` holds results of the Python
 * version, and the tests of both compare themselves with it.
 */

const LEVELS = [0.02, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.98];
const FALL = 0.15;
const JUMP = 0.3;
const DRIFT = 0.02;
const AGAIN = 0.35;
const DOUBT = 0.1;
const HINT_TRUST = 0.5;
const NONE_NEEDS = 5;
const FIRST_CUTS = 16;
const NEGLIGIBLE = 0.003;
const LOOK_CLOSER = 0.1;

type Vector = number[];
type Table = Vector[];

export interface SearchOptions {
  /** Cost of a replay from each step. Equal by default. */
  costs?: number[];
  /** Suspicion per step, from a judge for example. Never excludes other steps. */
  hints?: Record<number, number>;
  /** Steps that may be decisive and may be replayed from. All by default. */
  allowed?: number[];
  /** Chance that a single step decides at all, before any replay. */
  decisive?: number;
}

export class StepSearch {
  readonly allowed: number[];
  private readonly costs: number[];
  private readonly oddsAgainst: number;
  private readonly calm: number;
  private readonly share: number[];
  private readonly end: Vector;
  private failed: number[];
  private passed: number[];
  private cuts: number[];
  private chain!: Chain;
  private chances!: number[];

  constructor(steps: number, { costs, hints, allowed, decisive = 0.5 }: SearchOptions = {}) {
    this.allowed = allowed ? [...allowed].sort((a, b) => a - b) : range(steps);
    this.costs = this.allowed.map((j) => costs?.[j] ?? 1);
    const n = this.allowed.length;
    const total = hints ? sum(this.allowed.map((j) => hints[j] ?? 0)) : 0;
    const prior = Math.min(Math.max(decisive, DOUBT), 1 - DOUBT);
    this.oddsAgainst = (1 - prior) / prior;
    this.calm = Math.log(1 - prior);
    this.share = this.allowed.map((j) => (total ? (1 - HINT_TRUST) / n + (HINT_TRUST * (hints![j] ?? 0)) / total : 1 / n));
    // Keeping every step gives the recorded failure. If the steps end before the run does, little is known.
    this.end = this.allowed[n - 1] < steps - 1 ? [...LEVELS] : LEVELS.map((_, i) => (i === LEVELS.length - 1 ? 1 : 0));
    this.failed = Array(n).fill(0);
    this.passed = Array(n).fill(0);
    this.cuts = n > 1.5 * FIRST_CUTS ? unique(range(FIRST_CUTS).map((i) => Math.floor((i * n) / FIRST_CUTS))) : range(n);
    this.refresh();
  }

  /** Records the outcome of one replay that started at `step`. */
  update(step: number, failed: boolean) {
    const at = this.allowed.indexOf(step);
    (failed ? this.failed : this.passed)[at]++;
    this.cuts = unique([...this.cuts, at]);
    this.refresh();
  }

  /** The most likely decisive step, or null for "no single step", and its probability. */
  best(): [step: number | null, chance: number] {
    let best = 0;
    this.chances.forEach((chance, i) => chance > this.chances[best] && (best = i));
    return [best ? this.allowed[best - 1] : null, this.chances[best]];
  }

  /** Whether the search may stop. "No single step" must be surer, unless it was expected. */
  isSettled(confidence: number): boolean {
    const [step, sure] = this.best();
    if (sure < confidence || sum(this.failed) + sum(this.passed) === 0) return false;
    const surer = Math.max(1, NONE_NEEDS / Math.max(1, this.oddsAgainst));
    return step !== null || ((1 - sure) / sure) * this.oddsAgainst <= (1 - confidence) / surer;
  }

  /** The chance of "no single step", then of every allowed step. */
  posterior(): number[] {
    return [...this.chances];
  }

  /** Expected failure rates if `step` decides: when it is done again, and when it is kept. */
  rates(step: number): [redone: number, kept: number] {
    return this.chain.around[this.block(step)];
  }

  /** How much each step raised the chance of failing, as far as the replays tell. */
  blame(): Map<number, number> {
    const shares = new Map<number, number>();
    this.blocks().forEach(([first, last], b) => {
      for (let i = first; i < last; i++) shares.set(this.allowed[i], this.chain.rises[b] / (last - first));
    });
    return shares;
  }

  /** The step whose replay is expected to teach most about the decisive step, per unit of cost. */
  nextProbe(): number {
    const { views } = this.chain;
    const total = sum(views.map(([chance]) => chance));
    let best = 0;
    let most = -Infinity;
    this.cuts.forEach((at, j) => {
      const chance = sum(views.map(([p, fails]) => p * fails[j])) / total;
      const value = (entropy(chance) - sum(views.map(([p, fails]) => p * entropy(fails[j]))) / total) / this.costs[at];
      if (value > most) [most, best] = [value, at];
    });
    return this.allowed[best];
  }

  /** Several probes to run at the same time, each chosen as if the ones before it went as expected. */
  nextProbes(count: number): number[] {
    let ahead: StepSearch = this;
    const probes: number[] = [];
    for (;;) {
      const step = ahead.nextProbe();
      probes.push(step);
      if (probes.length >= count) return probes;
      if (ahead === this) {
        ahead = Object.assign(Object.create(StepSearch.prototype), this) as StepSearch;
        ahead.failed = [...this.failed];
        ahead.passed = [...this.passed];
      }
      ahead.update(step, ahead.failRate(step) >= 0.5);
    }
  }

  /** The chance that a replay from `step` fails, given all replays so far. */
  failRate(step: number): number {
    const j = this.block(step);
    return sum(this.chain.views.map(([p, fails]) => p * fails[j])) / sum(this.chain.views.map(([p]) => p));
  }

  private block(step: number): number {
    const at = this.allowed.indexOf(step);
    return this.cuts.filter((cut) => cut <= at).length - 1;
  }

  private blocks(): [number, number][] {
    return this.cuts.map((cut, i) => [cut, this.cuts[i + 1] ?? this.allowed.length]);
  }

  private refresh() {
    const seenAny = sum(this.failed) + sum(this.passed) > 0;
    for (;;) {
      const blocks = this.blocks();
      const shares = blocks.map(([a, b]) => sum(this.share.slice(a, b)));
      const chain = new Chain(
        blocks.map(([a]) => likelihood(this.failed[a], this.passed[a])),
        shares.map((share) => 1 - Math.exp(this.calm * share)),
        blocks.map(([a, b]) => b - a),
        this.end,
      );
      this.chain = chain;
      const wide = seenAny
        ? blocks.flatMap(([a, b], i) =>
            b - a > 1 && Math.max(chain.chances[i + 1], chain.rises[i]) >= LOOK_CLOSER ? [Math.floor((a + b) / 2)] : [],
          )
        : [];
      if (!wide.length) {
        this.chances = [chain.chances[0]];
        blocks.forEach(([a, b], i) => {
          for (let j = a; j < b; j++) this.chances.push((chain.chances[i + 1] * this.share[j]) / shares[i]);
        });
        return;
      }
      this.cuts = unique([...this.cuts, ...wide]);
    }
  }
}

/** Exact inference about f, given the replays: one hypothesis for "no jump", one per place for "the last jump is here". */
class Chain {
  readonly chances: number[];
  readonly around: [number, number][];
  readonly views: [chance: number, fails: number[]][] = [];
  readonly rises: number[] = [];

  constructor(seen: Vector[], jump: number[], sizes: number[], end: Vector) {
    const n = seen.length;
    const moves = jump.map((p, i) => movesOf(p, sizes[i]));
    const [ends, endsLog] = fromEnd(moves.map((m) => m.calm), seen, end);
    const [freeEnds] = fromEnd(moves.map((m) => m.free), seen, end);
    const [starts, startsLog] = fromStart(moves.map((m) => m.freeT), seen);
    const [calmStarts] = fromStart(moves.map((m) => m.calmT), seen);

    const befores = range(n).map((k) => times(through(moves[k].leap, ends[k + 1]), seen[k]));
    const scores = [endsLog[0], ...range(n).map((k) => endsLog[k + 1] + startsLog[k] + Math.log(dot(befores[k], starts[k])))];
    const top = Math.max(...scores);
    const weights = scores.map((score) => Math.exp(score - top));
    const total = sum(weights);
    this.chances = weights.map((w) => w / total);

    const after = (k: number) => through(moves[k].leapT, times(starts[k], seen[k]));
    this.around = range(n).map((k) => [rate(times(befores[k], starts[k])), rate(times(after(k), ends[k + 1]))]);

    if (this.chances[0] >= NEGLIGIBLE) this.views.push([this.chances[0], range(n).map((j) => rate(times(ends[j], calmStarts[j])))]);
    for (let k = 0; k < n; k++) {
      if (this.chances[k + 1] < NEGLIGIBLE) continue;
      const fails: number[] = Array(n).fill(0);
      fails[k] = this.around[k][0];
      let v = befores[k];
      for (let j = k - 1; j >= 0; j--) {
        v = scaled(times(through(moves[j].free, v), seen[j]))[0];
        fails[j] = rate(times(v, starts[j]));
      }
      v = after(k);
      for (let j = k + 1; j < n; j++) {
        fails[j] = rate(times(v, ends[j]));
        if (j < n - 1) v = scaled(through(moves[j].calmT, times(v, seen[j])))[0];
      }
      this.views.push([this.chances[k + 1], fails]);
    }

    for (let j = 0; j < n; j++) {
      const redone = times(starts[j], seen[j]);
      const kept = freeEnds[j + 1];
      const here = times(redone, through(moves[j].free, kept));
      const all = sum(here);
      this.rises.push(dot(redone, through(moves[j].free, times(kept, LEVELS))) / all - dot(here, LEVELS) / all);
    }
  }
}

function fromEnd(moves: Table[], seen: Vector[], end: Vector): [Vector[], number[]] {
  let v = scaled(end)[0];
  let scale = 0;
  const found = [v];
  const logs = [0];
  for (let i = moves.length - 1; i >= 0; i--) {
    const [next, size] = scaled(times(through(moves[i], v), seen[i]));
    v = next;
    scale += Math.log(size);
    found.unshift(v);
    logs.unshift(scale);
  }
  return [found, logs];
}

function fromStart(movesT: Table[], seen: Vector[]): [Vector[], number[]] {
  let v: Vector = LEVELS.map(() => 1);
  let scale = 0;
  const found = [v];
  const logs = [0];
  movesT.forEach((move, i) => {
    const [next, size] = scaled(through(move, times(v, seen[i])));
    v = next;
    scale += Math.log(size);
    found.push(v);
    logs.push(scale);
  });
  return [found, logs];
}

/**
 * Proof that keeping a step fails more often than doing it again, on fresh replays that come in pairs.
 *
 * Start with 1 and bet on every pair. If the step makes no difference, no way of betting has an expected gain, so the
 * money ever reaches 1/alpha with chance at most alpha (Ville's inequality), however long one goes on.
 */
export class Bet {
  private readonly before: [number, number];
  private readonly after: [number, number];
  private money = 1;
  private most = 1;

  constructor(redone: number, kept: number) {
    this.before = [4 * redone, 4 * (1 - redone)];
    this.after = [4 * kept, 4 * (1 - kept)];
  }

  add(redoneFailed: boolean, keptFailed: boolean) {
    const [redone, kept] = this.rates();
    if (kept > redone) {
      const even = (redone + kept) / 2;
      this.money *= redoneFailed ? redone / even : (1 - redone) / (1 - even);
      this.money *= keptFailed ? kept / even : (1 - kept) / (1 - even);
      this.most = Math.max(this.most, this.money);
    }
    this.before[redoneFailed ? 0 : 1]++;
    this.after[keptFailed ? 0 : 1]++;
  }

  get pValue(): number {
    return Math.min(1, 1 / this.most);
  }

  get isHopeless(): boolean {
    const [redone, kept] = this.rates();
    return kept <= redone || this.money < 0.1;
  }

  private rates(): number[] {
    return [this.before, this.after].map(([fails, passes]) => Math.min(Math.max(fails / (fails + passes), 0.03), 0.97));
  }
}

/** Fewest pairs of replays with which a proof is possible at all. */
export function pairsThatCanProve(alpha: number): number {
  const bet = new Bet(0, 1);
  let pairs = 0;
  for (; bet.pValue > alpha; pairs++) bet.add(false, true);
  return pairs;
}

// Moves of f, as [level when the step is done again][level when it is kept]: how likely the first is, given the second.

interface Moves {
  calm: Table;
  calmT: Table;
  leap: Table;
  leapT: Table;
  free: Table;
  freeT: Table;
}

const isJump = (redone: number, kept: number) => Math.abs(kept - redone) >= JUMP - 1e-9;
const NEAR = byColumn((redone, kept) => (redone !== kept && !isJump(redone, kept) ? 1 : 0));
const FAR = byColumn((redone, kept) => (!isJump(redone, kept) ? 0 : redone < kept ? 2 * (1 - redone) + 0.1 : FALL));

const known = new Map<string, Moves>();

function movesOf(jump: number, size: number): Moves {
  const key = `${jump} ${size}`;
  let moves = known.get(key);
  if (!moves) {
    const drift = 1 - (1 - DRIFT) ** size;
    const stay = NEAR.map((row, a) => row.map((near, b) => (1 - drift) * (a === b ? 1 : 0) + drift * near));
    const again = jump * AGAIN;
    const calm = stay.map((row) => row.map((x) => (1 - jump) * x));
    const leap = FAR.map((row) => row.map((x) => jump * x));
    const free = stay.map((row, a) => row.map((x, b) => (1 - again) * x + again * FAR[a][b]));
    moves = { calm, calmT: transposed(calm), leap, leapT: transposed(leap), free, freeT: transposed(free) };
    if (known.size > 2000) known.clear();
    known.set(key, moves);
  }
  return moves;
}

function byColumn(weight: (redone: number, kept: number) => number): Table {
  const table = LEVELS.map((redone) => LEVELS.map((kept) => weight(redone, kept)));
  const totals = LEVELS.map((_, b) => sum(table.map((row) => row[b])));
  return table.map((row) => row.map((w, b) => (totals[b] ? w / totals[b] : 0)));
}

const range = (n: number) => Array.from({ length: n }, (_, i) => i);
const unique = (values: number[]) => [...new Set(values)].sort((a, b) => a - b);
const transposed = (table: Table): Table => table[0].map((_, b) => table.map((row) => row[b]));
const times = (a: Vector, b: Vector) => a.map((x, i) => x * b[i]);
const through = (table: Table, v: Vector) => table.map((row) => dot(row, v));
const rate = (weights: Vector) => dot(weights, LEVELS) / sum(weights);

function sum(v: Vector): number {
  let total = 0;
  for (const x of v) total += x;
  return total;
}

function dot(a: Vector, b: Vector): number {
  let total = 0;
  for (let i = 0; i < a.length; i++) total += a[i] * b[i];
  return total;
}

function scaled(v: Vector): [Vector, number] {
  const size = Math.max(...v);
  return [v.map((x) => x / size), size];
}

function likelihood(failed: number, passed: number): Vector {
  const logs = LEVELS.map((level) => failed * Math.log(level) + passed * Math.log(1 - level));
  const top = Math.max(...logs);
  return logs.map((x) => Math.exp(x - top));
}

const entropy = (p: number) => (p <= 0 || p >= 1 ? 0 : -p * Math.log(p) - (1 - p) * Math.log(1 - p));
