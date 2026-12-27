import type { RunStatus } from '../types/api';
import type { Step, Version } from './trace';

/** Where the course of a run ends: at home (it worked), on the reef (it failed), or still at sea (nobody can say). */
export type Ending = 'home' | 'lost' | 'open';

export function endingOf(version: Version, status: RunStatus): Ending {
  const isOriginal = version.id === 'original';
  if (version.cause || version.origin?.tone === 'failure' || (isOriginal && status === 'failed')) return 'lost';
  return version.steps.length > 0 && version.steps.every((s) => s.tone === 'pass' || s.tone === 'warning') ? 'home' : 'open';
}

const MOST_SHIPS = 40;

/** One entry for each replay, true if it failed. More than 40 replays are drawn as 40 ships in the same proportion. */
export function fleetOf({ failed, tried }: NonNullable<Step['restarts']>): boolean[] {
  const size = Math.min(tried, MOST_SHIPS);
  let lost = Math.round((failed / tried) * size);
  if (failed > 0) lost = Math.max(1, lost);
  if (failed < tried) lost = Math.min(size - 1, lost);
  return Array.from({ length: size }, (_, i) => i >= size - lost);
}

type Point = [number, number];

/** A coast that is never quite straight, and always the same for the same seed. */
export const wobble = (at: number, seed: number) =>
  (Math.sin(at * 3 + seed) + 0.6 * Math.sin(at * 7 + seed * 2.3) + 0.35 * Math.sin(at * 17 + seed * 4.1)) / 1.95;

const outline = (points: Point[]) => `M${points.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join('L')}Z`;

export interface Chart {
  home: Point;
  reef: Point;
  island: string;
  rocks: string;
  /** The point of each step, and the course through all of them. */
  at: Point[];
  course: string;
}

/** Everything on the chart that depends only on its size, the number of steps and how the run ended. */
export function chartOf(width: number, height: number, steps: number, ending: Ending): Chart {
  const home: Point = [width - 96, height * 0.27];
  const reef: Point = [width - 104, height * 0.77];
  const size = height * 0.24;

  // A crescent, open towards the ships.
  const middle: Point = [home[0] + size * 0.7, home[1]];
  const island: Point[] = [];
  for (let a = -2.3; a <= 2.3; a += 0.1) {
    const r = size * (1 + 0.09 * wobble(a, 2));
    island.push([middle[0] + r * Math.cos(a), middle[1] + r * Math.sin(a)]);
  }
  for (let a = 1.75; a >= -1.75; a -= 0.1) {
    const r = size * (0.56 + 0.06 * wobble(a, 5));
    island.push([middle[0] - size * 0.42 + r * Math.cos(a), middle[1] + r * Math.sin(a)]);
  }

  const rocks = ([[0, 0, 8], [24, -14, 5], [-20, 12, 5], [30, 12, 7], [6, 22, 5], [-10, -18, 4]] as const).map(([dx, dy, r], i) =>
    outline(Array.from({ length: 14 }, (_, k): Point => {
      const a = (k / 14) * Math.PI * 2;
      const s = r * (1 + 0.28 * wobble(a, i * 3 + 1));
      return [reef[0] + dx + s * Math.cos(a), reef[1] + dy + s * Math.sin(a)];
    })),
  );

  const end: Point = ending === 'home' ? [home[0] - 8, home[1]] : ending === 'lost' ? [reef[0] - 26, reef[1] - 4] : [width * 0.66, height * 0.5];
  const [a, b, c]: Point[] = [[0, height * 0.66], [width * 0.24, height * 0.36], [width * 0.46, height * (ending === 'home' ? 0.6 : 0.34)]];
  const curve = (t: number) =>
    ([0, 1] as const).map((n) => (1 - t) ** 3 * a[n] + 3 * (1 - t) ** 2 * t * b[n] + 3 * (1 - t) * t * t * c[n] + t ** 3 * end[n]) as Point;
  const at = Array.from({ length: steps }, (_, i) => curve(steps === 1 ? 1 : 0.07 + (0.93 * i) / (steps - 1)));
  return {
    home,
    reef,
    island: outline(island),
    rocks: rocks.join(''),
    at,
    course: `M${a.join(' ')}C${b.join(' ')} ${c.join(' ')} ${end.join(' ')}`,
  };
}

/** The way of one replay from its step to the harbour or the reef. */
export function wayOf(chart: Chart, step: number, ship: number, isLost: boolean, place: number): string {
  const [x, y] = chart.at[step];
  const next = chart.at[step + 1] ?? chart.reef;
  const heading = Math.atan2(next[1] - y, next[0] - x);
  const end: Point = isLost
    ? [chart.reef[0] + Math.cos(place * 2.4) * Math.sqrt(place + 0.6) * 7, chart.reef[1] + Math.sin(place * 2.4) * Math.sqrt(place + 0.6) * 5]
    : [chart.home[0] + 8 - Math.floor(place / 5) * 17, chart.home[1] + ((place % 5) - 2) * 9];
  const reach = Math.hypot(end[0] - x, end[1] - y) * 0.42;
  const lean = heading + 0.7 * wobble(ship * 1.7, step + 1);
  const inward = isLost ? heading : 0.1 * wobble(ship, 3);
  const p = [x + Math.cos(lean) * reach, y + Math.sin(lean) * reach, end[0] - Math.cos(inward) * reach, end[1] - Math.sin(inward) * reach, ...end];
  return `M${x.toFixed(1)} ${y.toFixed(1)}C${p.map((v) => v.toFixed(1)).join(' ')}`;
}
