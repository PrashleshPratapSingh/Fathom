import React from 'react';
import { Tone } from '../utils/trace';

const FILL: Record<Tone, string> = {
  pass: 'bg-home',
  warning: 'bg-amber',
  failure: 'bg-sunk',
  unchecked: 'bg-deep border-2 border-soft',
  running: 'bg-shoal border-2 border-ink',
  held: 'bg-deep border-2 border-dashed border-soft',
};

/** The small colour block that stands for a result. Always shown next to the word for it. */
export const ToneMark: React.FC<{ tone: Tone }> = ({ tone }) => (
  <span aria-hidden="true" className={`inline-block h-3 w-3 shrink-0 rounded-full ${FILL[tone]}`} />
);

export const TONE_TEXT: Record<Tone, string> = {
  pass: 'text-home',
  warning: 'text-warn',
  failure: 'text-sunk',
  unchecked: 'text-soft',
  running: 'text-ink',
  held: 'text-soft',
};
