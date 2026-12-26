import React from 'react';
import { Tone } from '../utils/trace';

const FILL: Record<Tone, string> = {
  pass: 'bg-moss',
  warning: 'bg-ocher',
  failure: 'bg-flare',
  unchecked: 'bg-white border-2 border-ink-soft',
  running: 'bg-water-dark border-2 border-ink',
  held: 'bg-white border-2 border-dashed border-ink-soft',
};

/** The small colour block that stands for a result. Always shown next to the word for it. */
export const ToneMark: React.FC<{ tone: Tone }> = ({ tone }) => (
  <span aria-hidden="true" className={`inline-block h-3 w-3 shrink-0 ${FILL[tone]}`} />
);

export const TONE_TEXT: Record<Tone, string> = {
  pass: 'text-moss',
  warning: 'text-ocher-text',
  failure: 'text-flare-text',
  unchecked: 'text-ink-soft',
  running: 'text-ink',
  held: 'text-ink-soft',
};
