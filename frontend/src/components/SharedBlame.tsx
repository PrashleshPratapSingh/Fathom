import React from 'react';
import { SpanResponse } from '../types/api';
import { asPercent } from '../utils/format';
import { blameOf, Version } from '../utils/trace';

interface SharedBlameProps {
  version: Version;
  nameOf: (span: SpanResponse) => string;
  onSelect: (id: string) => void;
}

/** How the chance of failing grew to certainty, when more than one place added to it. */
export const SharedBlame: React.FC<SharedBlameProps> = ({ version, nameOf, onSelect }) => {
  const parts = blameOf(version);
  if (!parts.length) return null;
  let before = 0;
  return (
    <section aria-labelledby="shared-blame" className="mt-6 max-w-[44rem]">
      <h3 id="shared-blame" className="font-semibold">
        Where the risk of failing came from
      </h3>
      <ol className="mt-3 space-y-3">
        {parts.map(({ step, share }) => {
          const from = before;
          before += share;
          return (
            <li
              key={step?.span.id ?? 'start'}
              className="grid grid-cols-[minmax(0,1fr)_6.25rem] items-end gap-x-4 split:grid-cols-[13rem_minmax(0,1fr)_6.25rem] split:items-center"
            >
              <span className="col-span-2 min-w-0 truncate split:col-span-1">
                {step ? (
                  <button type="button" className="link max-w-full truncate" onClick={() => onSelect(step.span.id)}>
                    Step {step.number}, {nameOf(step.span)}
                  </button>
                ) : (
                  'Before the first step'
                )}
              </span>
              <span aria-hidden="true" className="block h-6 bg-shoal">
                <span className="block h-full bg-sunk" style={{ marginLeft: `${from * 100}%`, width: `${share * 100}%` }} />
              </span>
              <span className="font-semibold">
                {step ? '+' : ''}
                {asPercent(share)}
              </span>
            </li>
          );
        })}
      </ol>
      <p className="mt-3 max-w-[65ch] text-small text-soft">
        An estimate from the replays. {parts[0].step === null && 'What was there before the first step comes from the prompt, the model, the tools and the task.'}
      </p>
    </section>
  );
};
