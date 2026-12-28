import React, { useEffect, useState } from 'react';
import { CauseSummary, SurveyResponse } from '../types/api';
import { errorText, getCauses, getSurveys } from '../utils/api';
import { asPercent, formatAge, plural, stepName } from '../utils/format';
import { groupByStep, scaleOf } from '../utils/overview';

interface OverviewProps {
  isDevMode: boolean;
  /** Changes when the data should be loaded again. */
  version: number;
  onSelectRun: (runId: string) => void;
}

const signed = (share: number) => `${share > 0 ? '+' : ''}${Math.round(share * 100)}%`;

/** All examined runs together: which step decided how many failures, and what surveys of many runs found. */
export const Overview: React.FC<OverviewProps> = ({ isDevMode, version, onSelectRun }) => {
  const [data, setData] = useState<{ causes: CauseSummary[]; surveys: SurveyResponse[] } | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let isCurrent = true;
    Promise.all([getCauses(), getSurveys()])
      .then(([causes, surveys]) => isCurrent && (setData({ causes, surveys }), setError(null)))
      .catch((e) => isCurrent && setError(errorText(e)));
    return () => {
      isCurrent = false;
    };
  }, [version]);

  if (error) return <p role="alert" className="mx-5 mt-8 bg-sunk-soft p-4 split:mx-8">{error}</p>;
  if (!data) return <p className="px-5 pt-8 split:px-8">Loading overview</p>;

  const { causes, surveys } = data;
  const groups = groupByStep(causes);
  const decided = causes.filter((c) => c.step !== null).length;

  return (
    <div className="px-5 pb-12 pt-6 split:px-8 split:pt-8">
      <h2 className="max-w-[40ch] text-headline font-bold tracking-tight [text-wrap:balance]">
        {causes.length === 0
          ? 'No failed runs have been examined yet'
          : `One step decided ${decided} of ${plural(causes.length, 'examined failure')}`}
      </h2>
      {causes.length === 0 && (
        <p className="mt-2 max-w-[65ch]">
          Search for the cause of a failed run with <code className="font-code text-small">find_cause</code> and send it here with{' '}
          <code className="font-code text-small">publish_cause</code>. The results of all runs are then collected on this page.
        </p>
      )}

      {groups.length > 0 && (
        <section aria-labelledby="by-step" className="mt-7 max-w-[52rem]">
          <h3 id="by-step" className="font-semibold">
            Failures by the step that decided them
          </h3>
          <ul className="mt-3 border-t border-line">
            {groups.map(({ step, causes: members, proven }) => (
              <li
                key={step ?? ''}
                className="grid gap-x-6 gap-y-2 border-b border-line py-4 split:grid-cols-[14rem_minmax(0,1fr)]"
              >
                <div className="min-w-0">
                  <p className="break-words font-semibold">{step === null ? 'No single step' : stepName(step, isDevMode)}</p>
                  <p className="text-small text-soft">
                    {plural(members.length, 'run')}
                    {step !== null && `, ${proven} proven`}
                  </p>
                </div>
                <ul className="flex flex-wrap gap-1 self-center">
                  {members.map((cause) => (
                    <li key={cause.run_id}>
                      <button
                        type="button"
                        title={cause.name}
                        aria-label={`Open ${cause.name}${step === null ? '' : cause.proven ? ', proven' : ', likely'}`}
                        onClick={() => onSelectRun(cause.run_id)}
                        className={`block h-6 w-6 rounded-full border-2 hover:border-ink ${
                          step === null ? 'border-soft bg-mid' : cause.proven ? 'border-sunk bg-sunk' : 'border-sunk bg-sunk-soft'
                        }`}
                      />
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ul>
          <p className="mt-3 max-w-[65ch] text-small text-soft">
            Every mark is one run. Filled ones are proven by replays, light ones are likely. Choose a mark to open its run.
          </p>
        </section>
      )}

      {surveys.map((survey) => (
        <Survey key={survey.id} survey={survey} isDevMode={isDevMode} />
      ))}
    </div>
  );
};

const Survey: React.FC<{ survey: SurveyResponse; isDevMode: boolean }> = ({ survey, isDevMode }) => {
  const at = scaleOf(survey.by_step);
  const again = Math.round(survey.repeat_rate * survey.failures);
  return (
    <section aria-label={`Survey: ${survey.name}`} className="mt-10 max-w-[52rem]">
      <h3 className="text-title font-bold">{survey.name}</h3>
      <p className="text-small text-soft">
        {plural(survey.failures, 'failed run')}, {plural(survey.replays, 'replay')}, {formatAge(survey.created_at)}
      </p>
      <p className="mt-3 max-w-[65ch]">{survey.explanation}</p>
      <div aria-hidden="true" className="mt-4 flex h-6 max-w-[44rem]">
        <span className="bg-sunk" style={{ width: `${survey.repeat_rate * 100}%` }} />
        <span className="flex-1 bg-home" />
      </div>
      <p className="mt-1 flex max-w-[44rem] justify-between gap-4 text-small">
        <span>{again} failed again when started over</span>
        <span className="text-right">{survey.failures - again} worked</span>
      </p>

      {survey.by_step.length > 0 && (
        <table className="mt-6 w-full max-w-[44rem] table-fixed text-left">
          <caption className="pb-2 text-left font-semibold">How many more runs fail when a step is kept than when it is redone</caption>
          <thead className="sr-only">
            <tr>
              <th>Step</th>
              <th>Range that fits the replays</th>
              <th>Best estimate</th>
            </tr>
          </thead>
          <tbody>
            {survey.by_step.map((step) => {
              const matters = step.p_value <= 0.05;
              return (
                <tr key={step.name} className="border-t border-line">
                  <th scope="row" className="w-2/5 break-words py-2.5 pr-4 font-normal">
                    {stepName(step.name, isDevMode).replace(/_/g, '_\u200b')}
                  </th>
                  <td className="py-2.5">
                    <span className="sr-only">
                      {signed(step.low)} to {signed(step.high)}
                    </span>
                    <span aria-hidden="true" className="relative block h-4">
                      <span className="absolute inset-y-0 w-px bg-ink" style={{ left: `${at(0)}%` }} />
                      <span
                        className={`absolute top-1.5 h-1 ${matters ? 'bg-sunk' : 'bg-shoal'}`}
                        style={{ left: `${at(step.low)}%`, width: `${at(step.high) - at(step.low)}%` }}
                      />
                      <span
                        className={`absolute top-0.5 h-3 w-3 -translate-x-1/2 rounded-full ${matters ? 'bg-sunk' : 'bg-soft'}`}
                        style={{ left: `${at(step.blame)}%` }}
                      />
                    </span>
                  </td>
                  <td className={`w-16 py-2.5 pl-3 text-right font-semibold ${matters ? 'text-sunk' : ''}`}>{signed(step.blame)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      <p className="mt-3 max-w-[65ch] text-small text-soft">
        A line shows the range that fits the replays. Red steps matter: a step without effect turns red in at most 5% of surveys. A single step raised the risk by half or more in
        at most {asPercent(survey.ceiling)} of these failures, as an estimate, and in at most {asPercent(survey.ceiling_sure)} with 95% confidence.
      </p>
    </section>
  );
};
