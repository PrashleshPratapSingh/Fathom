import React, { useRef } from 'react';
import { formatDuration, stepName } from '../utils/format';
import { explanationOf, isDecisive, KIND_LABEL, noteFor, Step, Tone, Version } from '../utils/trace';
import { useMedia } from '../utils/useMedia';
import { Restarts } from './Restarts';
import { TONE_TEXT, ToneMark } from './ToneMark';

interface DepthChartProps {
  version: Version;
  selectedId: string | null;
  isDevMode: boolean;
  onSelect: (spanId: string) => void;
}

const LAYER_FILL: Record<Tone, string> = {
  pass: 'fill-home',
  warning: 'fill-amber',
  failure: 'fill-sunk',
  unchecked: 'fill-deep stroke-soft',
  running: 'fill-shoal stroke-ink',
  held: 'fill-deep stroke-soft [stroke-dasharray:4_3]',
};

const NUMBER_FILL: Record<Tone, string> = {
  pass: 'fill-deep',
  warning: 'fill-on-amber',
  failure: 'fill-on-sunk',
  unchecked: 'fill-ink',
  running: 'fill-ink',
  held: 'fill-ink',
};

function ticks(total: number, height: number): number[] {
  const rough = total / Math.max(3, height / 100);
  const power = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((m) => m * power).find((s) => s >= rough)!;
  const marks: number[] = [];
  for (let t = 0; t <= total + step * 0.001; t += step) marks.push(t);
  return marks;
}

function tickLabel(ms: number, total: number): string {
  if (total < 1000) return `${Number(ms.toPrecision(3))} ms`;
  return `${Number((ms / 1000).toPrecision(3))} s`;
}

/**
 * The run as a sounding: depth is time, each step is a layer as thick as it was long,
 * and steps that overlapped sit side by side. Each layer opens out into its own row.
 */
export const DepthChart: React.FC<DepthChartProps> = ({ version, selectedId, isDevMode, onSelect }) => {
  const list = useRef<HTMLOListElement>(null);
  const { steps, cause, timing, total, lanes } = version;

  const isNarrow = useMedia('(max-width: 767px)');
  const AXIS = isNarrow ? 46 : 52;
  const LEADER = isNarrow ? 22 : 44;

  const row = isNarrow ? 72 : Math.min(108, Math.max(60, Math.floor(480 / steps.length)));
  const height = row * steps.length;
  const laneWidth = isNarrow ? Math.max(12, 40 / lanes) : lanes === 1 ? 72 : lanes <= 3 ? 44 : 28;
  const core = lanes * laneWidth;
  const width = AXIS + core + LEADER;
  const y = (t: number) => (total > 0 ? (t / total) * height : 0);

  // The origin and the selected step open out into their row; the others get a thin line, drawn on top.
  const isOpen = (step: Step) => step.role === 'origin' || step.span.id === selectedId;

  const moveFocus = (event: React.KeyboardEvent) => {
    const direction = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0;
    if (!direction) return;
    const buttons = Array.from(list.current?.querySelectorAll('button') ?? []);
    const next = buttons[buttons.indexOf(document.activeElement as HTMLButtonElement) + direction];
    if (!next) return;
    event.preventDefault();
    next.focus();
    next.click();
  };

  return (
    <div>
      {steps.some((step) => step.restarts) &&
        (isNarrow ? (
          <p className="mb-4 text-small">The counts are replays that kept everything before that step and redid the rest.</p>
        ) : (
          <p className="mb-4 flex max-w-[65ch] flex-wrap items-center gap-x-1.5 text-small">
            Each square is one replay from that step on:
            <span className="inline-flex items-center gap-1.5">
              <span aria-hidden="true" className="h-2.5 w-2 bg-sunk" />
              failed,
            </span>
            <span className="inline-flex items-center gap-1.5">
              <span aria-hidden="true" className="h-2.5 w-2 bg-home" />
              worked.
            </span>
          </p>
        ))}
      <div className="flex" style={{ height }}>
        <svg width={width} height={height} aria-hidden="true" className="shrink-0 overflow-visible">
          <defs>
            <pattern id="after-origin" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="8" height="8" className="fill-sunk-soft" />
              <rect width="4" height="8" className="fill-sunk" />
            </pattern>
          </defs>

          <rect x={AXIS} width={core} height={height} className="fill-mid" />
          {timing !== 'none' &&
            ticks(total, height).map((t) => (
              <g key={t}>
                <line x1={AXIS - 6} x2={AXIS} y1={y(t)} y2={y(t)} className="stroke-soft" />
                <text
                  x={AXIS - 10}
                  y={y(t)}
                  dy={t === 0 ? '0.8em' : y(t) > height - 8 ? '0' : '0.35em'}
                  textAnchor="end"
                  className="fill-soft text-[12px]"
                >
                  {tickLabel(t, total)}
                </text>
              </g>
            ))}

          {[...steps].sort((a, b) => Number(isOpen(b)) - Number(isOpen(a))).map((step) => {
            const i = step.number - 1;
            const from = AXIS + (step.lane + 1) * laneWidth;
            const edge = AXIS + core;
            const top = y(step.start);
            const bottom = Math.max(y(step.end), top + 3);
            if (!isOpen(step)) {
              // From near the top of the layer: steps are listed by start time, so these lines never cross.
              const at = Math.min(top + 6, (top + bottom) / 2);
              return (
                <polyline
                  key={step.span.id}
                  points={`${from},${at} ${edge},${at} ${width},${(i + 0.5) * row}`}
                  className="fill-none stroke-soft"
                />
              );
            }
            const fill = step.role !== 'origin' ? 'fill-shallow' : isDecisive(step, version) ? 'fill-sunk' : 'fill-land';
            return (
              <polygon
                key={step.span.id}
                points={`${from},${top} ${edge},${top} ${width},${i * row} ${width},${(i + 1) * row} ${edge},${bottom} ${from},${bottom}`}
                className={fill}
              />
            );
          })}

          {steps.map((step) => {
            const top = y(step.start);
            const thickness = Math.max(3, y(step.end) - top);
            const x = AXIS + step.lane * laneWidth;
            const isCause = step.role === 'origin' && cause !== null;
            const isOutlined = !isCause && (step.tone === 'unchecked' || step.tone === 'held' || step.tone === 'running');
            const inset = isOutlined && thickness > 6 ? 1 : 0;
            return (
              <g key={step.span.id} onClick={() => onSelect(step.span.id)} className="cursor-pointer">
                <rect
                  x={x + 1 + inset}
                  y={top + 0.5 + inset}
                  width={laneWidth - (step.role === 'origin' && step.lane === lanes - 1 ? 1 : 2) - inset * 2}
                  height={Math.max(2, thickness - 1 - inset * 2)}
                  strokeWidth={isOutlined ? 1.5 : 0}
                  className={isCause ? (cause.proven ? 'fill-sunk' : 'fill-amber') : LAYER_FILL[step.tone]}
                  style={step.role === 'after' && step.tone === 'failure' ? { fill: 'url(#after-origin)' } : undefined}
                />
                {thickness >= 18 && laneWidth >= 18 && step.role !== 'after' && (
                  <text
                    x={x + laneWidth / 2}
                    y={top + thickness / 2}
                    dy="0.35em"
                    textAnchor="middle"
                    className={`text-small font-semibold ${NUMBER_FILL[isCause ? (cause.proven ? 'failure' : 'warning') : step.tone]}`}
                  >
                    {step.number}
                  </text>
                )}
              </g>
            );
          })}
        </svg>

        <ol ref={list} onKeyDown={moveFocus} className="min-w-0 flex-1">
          {steps.map((step) => {
            const isSelected = step.span.id === selectedId;
            const isOrigin = step.role === 'origin';
            const isRewound = step.span.id === version.rewoundId;
            const ground = isOrigin
              ? isDecisive(step, version)
                ? 'bg-sunk text-on-sunk'
                : 'bg-land'
              : isSelected
                ? 'bg-shallow'
                : 'border-b border-line hover:bg-mid';
            const excerpt = row >= 84 && step.tone !== 'held' ? explanationOf(step.span) : null;
            return (
              <li key={step.span.id} id={`step-${step.number}`} style={{ height: row }}>
                <button
                  type="button"
                  aria-current={isSelected ? 'step' : undefined}
                  onClick={() => onSelect(step.span.id)}
                  className={`flex h-full w-full items-center gap-4 px-3 text-left split:px-4 focus-visible:outline-offset-[-4px] ${ground}`}
                >
                  <span className="min-w-0 flex-1 pl-7 split:pl-9">
                    <span className="flex items-baseline">
                      <span className="-ml-7 w-7 split:-ml-9 split:w-9 shrink-0 text-title font-bold">{step.number}</span>
                      <span className={`truncate font-semibold ${isSelected ? 'underline decoration-2 underline-offset-4' : ''}`}>
                        {stepName(step.span.name, isDevMode)}
                      </span>
                    </span>
                    <span className="mt-0.5 flex min-w-0 items-center gap-2 text-small">
                      {!isOrigin && !(cause && step.tone === 'unchecked') && <ToneMark tone={step.tone} />}
                      {step.restarts && !isNarrow && <Restarts restarts={step.restarts} className={isOrigin || isSelected ? 'p-[3px]' : ''} />}
                      <span className={`truncate ${isOrigin || isSelected ? 'font-semibold' : TONE_TEXT[step.tone]}`}>
                        {noteFor(step, version)}
                        {isRewound && ', input edited'}
                        {isNarrow && timing !== 'none' && `, ${formatDuration(step.end - step.start)}`}
                      </span>
                    </span>
                    {excerpt && <span className="mt-0.5 block truncate text-small">{excerpt}</span>}
                  </span>
                  <span className="hidden shrink-0 text-right text-small split:block">
                    {timing !== 'none' && <span className="block font-semibold">{formatDuration(step.end - step.start)}</span>}
                    <span className="block">{KIND_LABEL[step.span.kind] ?? step.span.kind}</span>
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      </div>
      {timing !== 'measured' && (
        <p className="mt-4 max-w-[60ch] text-small text-soft" style={{ paddingLeft: AXIS }}>
          {timing === 'none'
            ? 'This run has no timings, so every step is drawn the same size.'
            : 'Start times were not recorded, so each step is drawn right after the one it follows.'}
        </p>
      )}
    </div>
  );
};
