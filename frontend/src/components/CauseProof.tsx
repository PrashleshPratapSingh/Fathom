import React from 'react';
import { RootCauseAttribution } from '../types/api';
import { asPercent, atMostPercent } from '../utils/format';

interface CauseProofProps {
  cause: RootCauseAttribution;
  stepNumber: number;
}

const Rate: React.FC<{ label: string; share: number }> = ({ label, share }) => (
  <div className="grid grid-cols-[minmax(0,1fr)_5.5rem] items-end gap-x-4 split:grid-cols-[13rem_minmax(0,1fr)_5.5rem] split:items-center">
    <dt className="col-span-2 split:col-span-1">{label}</dt>
    <dd className="contents">
      <span aria-hidden="true" className="h-6 bg-moss">
        <span className="block h-full bg-flare" style={{ width: `${share * 100}%` }} />
      </span>
      <span className="font-semibold">{asPercent(share)} failed</span>
    </dd>
  </div>
);

/** The experiment behind a cause: the same run, with the step kept and with the step done again. */
export const CauseProof: React.FC<CauseProofProps> = ({ cause, stepNumber }) => {
  if (cause.fail_rate_kept === null || cause.fail_rate_redone === null) return null;
  return (
    <section aria-label="How this was tested" className="mt-5 max-w-[44rem]">
      <dl className="space-y-3">
        <Rate label={`Keep step ${stepNumber}, redo the rest`} share={cause.fail_rate_kept} />
        <Rate label={`Redo step ${stepNumber} as well`} share={cause.fail_rate_redone} />
      </dl>
      {cause.p_value !== null && (
        <p className="mt-3 max-w-[65ch] text-small text-ink-soft">
          {cause.proven
            ? `If this step made no difference, a gap this big would show up in ${atMostPercent(cause.p_value)} of such tests.`
            : `This gap could be luck: a test finds one this big up to ${asPercent(cause.p_value)} of the time when the step makes no difference.`}
        </p>
      )}
    </section>
  );
};
