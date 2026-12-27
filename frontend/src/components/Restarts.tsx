import React from 'react';
import { Step } from '../utils/trace';

const WIDEST = 112;
const MOST = 40;

/** The replays that restarted at a step, one square each, failures first. Too many of them become a bar. */
export const Restarts: React.FC<{ restarts: NonNullable<Step['restarts']>; className?: string }> = ({
  restarts: { failed, tried },
  className = '',
}) => {
  const width = Math.min(8, WIDEST / tried);
  return (
    <span aria-hidden="true" className={`inline-flex shrink-0 bg-white ${className}`}>
      {tried <= MOST ? (
        Array.from({ length: tried }, (_, i) => (
          <span key={i} style={{ width }} className={`h-2.5 border-r border-white ${i < failed ? 'bg-flare' : 'bg-moss'}`} />
        ))
      ) : (
        <span className="flex h-2.5 bg-moss" style={{ width: WIDEST }}>
          <span className="bg-flare" style={{ width: `${(failed / tried) * 100}%` }} />
        </span>
      )}
    </span>
  );
};
