import React, { useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { RunStatus } from '../types/api';
import { isDecisive, Version } from '../utils/trace';
import { chartOf, endingOf, fleetOf, wayOf, wobble } from '../utils/voyage';

interface SeaChartProps {
  version: Version;
  status: RunStatus;
  selectedId: string | null;
  onSelect: (spanId: string) => void;
}

const HEIGHT = 288;
const HULL = 'M10 0Q3.5 4.8-8.5 4V-4Q3.5-4.8 10 0';
const SMALL_HULL = 'M8 0Q2.8 3.8-6.8 3.2V-3.2Q2.8-3.8 8 0';

/** Depths around the land, from far to near: how far each one reaches, and its colour. */
const DEPTHS = [
  [104, 'stroke-mid'],
  [66, 'stroke-shallow'],
  [34, 'stroke-shoal'],
  [11, 'stroke-tidal'],
] as const;

/**
 * The run as a voyage: every point is a step. The replays that started again at the chosen step sail on from there,
 * to the harbour if they worked and onto the reef if they failed. The step list below says the same in words.
 */
export const SeaChart: React.FC<SeaChartProps> = ({ version, status, selectedId, onSelect }) => {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const measure = () => setWidth(box.current!.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, []);

  const { steps } = version;
  const chart = useMemo(() => chartOf(width, HEIGHT, steps.length, endingOf(version, status)), [version, status, width, steps.length]);
  const chosen = Math.max(0, steps.findIndex((s) => s.span.id === selectedId));
  const { restarts } = steps[chosen];
  const fleet = useMemo(() => {
    if (!restarts || !width) return [];
    let home = 0;
    let lost = 0;
    return fleetOf(restarts).map((isLost, i) => ({ isLost, way: wayOf(chart, chosen, i, isLost, isLost ? lost++ : home++) }));
  }, [chart, chosen, restarts, width]);
  const next = chart.at[chosen + 1];
  const [x, y] = chart.at[chosen];
  const [bx, by] = chart.at[chosen - 1] ?? [x - 1, y];
  const turn = (next ? Math.atan2(next[1] - y, next[0] - x) : Math.atan2(y - by, x - bx)) * (180 / Math.PI);
  const labels = [
    { at: [chart.home[0] - 70, 38], count: restarts && restarts.tried - restarts.failed, word: 'worked', name: 'Worked', fill: 'fill-home' },
    { at: [chart.reef[0] - 70, HEIGHT - 18], count: restarts?.failed, word: 'failed', name: 'Failed', fill: 'fill-sunk' },
  ];

  return (
    <div ref={box} aria-hidden="true" className="mt-6 h-72 overflow-hidden rounded-2xl border border-ink bg-deep">
      {width > 0 && (
        <svg width={width} height={HEIGHT} className="block">
          <g strokeLinejoin="round" className="fill-none">
            {[0.12, 0.3, 0.5].map((part, i) => (
              <path
                key={part}
                className="stroke-line"
                d={`M${Array.from({ length: 73 }, (_, k) => `${(width * (part + 0.03 * wobble(k / 40, i * 4 + 1))).toFixed(1)} ${k * 4}`).join('L')}`}
              />
            ))}
            {DEPTHS.map(([reach, tint], i) => (
              <React.Fragment key={tint}>
                {[2, 0].map((edge) => (
                  <g key={edge} className={edge ? 'stroke-line' : tint}>
                    <path d={chart.island} strokeWidth={reach + edge} />
                    <path d={chart.rocks} strokeWidth={(i === 3 ? 34 : reach) + edge} />
                  </g>
                ))}
              </React.Fragment>
            ))}
            <path d={chart.island + chart.rocks} strokeWidth="1.75" className="fill-land stroke-ink" />
          </g>

          {labels.map(({ at, count, word, name, fill }) => (
            <text key={word} x={at[0]} y={at[1]} textAnchor="end" className={`text-title font-bold ${fill}`} style={{ paintOrder: 'stroke', stroke: 'var(--deep)', strokeWidth: 5, strokeLinejoin: 'round' }}>
              {count === undefined || count === null ? name : `${count} ${word}`}
            </text>
          ))}

          <path d={chart.course} className="fill-none stroke-ink" strokeWidth="2" strokeDasharray="1.5 5" strokeLinecap="round" />
          <g key={`${version.id} ${chosen}`}>
            {fleet.map(({ isLost, way }, i) => {
              const delay = { animationDelay: `${((i * 7) % fleet.length) * 25}ms` };
              return (
                <g key={i}>
                  <path d={way} pathLength={1} style={delay} className={`wake fill-none opacity-50 ${isLost ? 'stroke-sunk' : 'stroke-home'}`} />
                  <path
                    d={SMALL_HULL}
                    className={`ship ${isLost ? 'fill-sunk' : 'fill-home'}`}
                    style={{ ...delay, offsetPath: `path('${way}')`, offsetDistance: '100%' }}
                  />
                </g>
              );
            })}
          </g>

          {steps.map((step, i) => (
            <g key={step.span.id} onClick={() => onSelect(step.span.id)} className="cursor-pointer">
              <title>{`Step ${step.number}`}</title>
              <circle cx={chart.at[i][0]} cy={chart.at[i][1]} r="13" className="fill-transparent" />
              <circle
                cx={chart.at[i][0]}
                cy={chart.at[i][1]}
                r={step.role === 'origin' ? 6 : steps.length > 40 ? 2 : 4}
                strokeWidth="1.75"
                className={step.role !== 'origin' ? 'fill-deep stroke-ink' : isDecisive(step, version) ? 'fill-sunk stroke-sunk' : 'fill-amber stroke-ink'}
              />
            </g>
          ))}
          <path
            d={HULL}
            transform={`translate(${x} ${y}) rotate(${turn}) scale(1.9)`}
            strokeWidth="1.2"
            className={`pointer-events-none stroke-deep ${steps[chosen].role === 'origin' && isDecisive(steps[chosen], version) ? 'fill-sunk' : 'fill-ink'}`}
          />
          <text x={x} y={y + 34} textAnchor={x < 60 ? 'start' : 'middle'} className="fill-ink text-small font-semibold" style={{ paintOrder: 'stroke', stroke: 'var(--deep)', strokeWidth: 5, strokeLinejoin: 'round' }}>
            Step {steps[chosen].number}
          </text>
        </svg>
      )}
    </div>
  );
};

/** The coast between the list of runs and the open water. */
export const Coast: React.FC = () => (
  <svg viewBox="0 0 64 900" preserveAspectRatio="none" aria-hidden="true" className="pointer-events-none hidden h-full w-14 shrink-0 bg-deep split:block">
    {['mid', 'shallow', 'shoal', 'tidal', 'land'].map((tint, i) => (
      <path
        key={tint}
        vectorEffect="non-scaling-stroke"
        strokeWidth={tint === 'land' ? 2 : 1}
        className={tint === 'land' ? 'stroke-ink' : 'stroke-line'}
        fill={`var(--${tint})`}
        d={`M-4 -4L${Array.from({ length: 92 }, (_, k) => `${(54 - i * 10 + 4 * wobble(k / 11, 3 + i * 0.35) + wobble(k * 1.3, i)).toFixed(1)} ${k * 10 - 4}`).join('L')}L-4 906Z`}
      />
    ))}
  </svg>
);
