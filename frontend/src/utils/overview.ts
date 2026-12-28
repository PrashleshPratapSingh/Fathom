import type { CauseSummary } from '../types/api';

export interface StepGroup {
  /** Null when no single step decided the failure. */
  step: string | null;
  causes: CauseSummary[];
  proven: number;
}

/** Examined runs by the step that decided them, most runs first. Runs without a guilty step come last. */
export function groupByStep(causes: CauseSummary[]): StepGroup[] {
  const groups = new Map<string | null, CauseSummary[]>();
  for (const cause of causes) groups.set(cause.step, [...(groups.get(cause.step) ?? []), cause]);
  return [...groups]
    .map(([step, members]) => ({
      step,
      causes: [...members].sort((a, b) => Number(b.proven) - Number(a.proven) || b.confidence - a.confidence),
      proven: members.filter((c) => c.proven).length,
    }))
    .sort((a, b) => Number(a.step === null) - Number(b.step === null) || b.causes.length - a.causes.length);
}

/** Where a survey's numbers sit on a scale that holds every interval and zero. */
export function scaleOf(rows: { low: number; high: number }[]) {
  const from = Math.min(0, ...rows.map((r) => r.low));
  const to = Math.max(0.1, ...rows.map((r) => r.high));
  return (value: number) => ((value - from) / (to - from)) * 100;
}
