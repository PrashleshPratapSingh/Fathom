import React, { useState } from 'react';
import { EvaluationResponse, SpanResponse } from '../types/api';
import { asPercent, formatDuration, plural, stepName } from '../utils/format';
import { evaluationOf, explanationOf, KIND_LABEL, NoRewind, Step, TONE_LABEL } from '../utils/trace';
import { Payload } from './Payload';
import { Restarts } from './Restarts';
import { RewindEditor } from './RewindEditor';
import { TONE_TEXT, ToneMark } from './ToneMark';

interface NodeInspectorProps {
  step: Step;
  stepCount: number;
  noRewind: NoRewind | null;
  /** The step this one was rewound from, if any. */
  previous: SpanResponse | null;
  /** What replays showed about this step, if they point at it. */
  verdict: string | null;
  /** Chance that this step caused the failure, once replays tested it. */
  belief: number | null;
  blame: number | null;
  isDevMode: boolean;
  onBack: () => void;
  onRewind: (spanId: string, input: Record<string, unknown>) => Promise<void>;
  /** Looks again whether the agent is connected. */
  onCheckAgain: () => void;
}

/** What a replay did with a step, where that is not simply running it. */
const REPLAY_NOTE: Record<string, string> = {
  simulated: 'A stand-in answered here, because this step would change something for real.',
  reused: 'The agent made the same call as before, so the recorded answer was used. It was not sent again.',
  stopped: 'The replay stopped here, because this step would change something for real.',
};

const VERDICT = { pass: 'pass', warning: 'warning', failure: 'failure', error: 'unchecked' } as const;

const Check: React.FC<{ name: string; evaluation: EvaluationResponse; children: React.ReactNode }> = ({
  name,
  evaluation,
  children,
}) => {
  const tone = VERDICT[evaluation.verdict];
  return (
    <li className="border-t border-line py-3">
      <div className="flex items-center justify-between gap-4">
        <span className="font-semibold">{name}</span>
        <span className={`flex items-center gap-2 text-small font-semibold ${TONE_TEXT[tone]}`}>
          <ToneMark tone={tone} />
          {evaluation.verdict === 'error' ? 'Did not finish' : TONE_LABEL[tone]}
        </span>
      </div>
      <div className="mt-1 text-small">{evaluation.verdict === 'error' ? evaluation.error_message : children}</div>
    </li>
  );
};

/** Similarity on a 0 to 1 scale, with the pass mark. */
const DriftScale: React.FC<{ score: number; threshold: number }> = ({ score, threshold }) => {
  const at = `${Math.min(1, Math.max(0, score)) * 100}%`;
  return (
    <div aria-hidden="true" className="relative mt-2 h-3 bg-mid">
      <div className={`h-full ${score < threshold ? 'bg-sunk' : 'bg-home'}`} style={{ width: at }} />
      <div className="absolute -bottom-1 -top-1 w-0.5 bg-ink" style={{ left: `${threshold * 100}%` }} />
    </div>
  );
};

const Checks: React.FC<{ span: SpanResponse }> = ({ span }) => {
  const tool = evaluationOf(span, 'tool_check');
  const drift = evaluationOf(span, 'semantic_drift');
  const judge = evaluationOf(span, 'judge_llm');
  if (!tool && !drift && !judge) return null;

  const threshold = drift?.details?.drift_threshold;
  const judgeModel: string | undefined = judge?.details?.judge_model;
  return (
    <section>
      <h3 className="pb-2 font-semibold">Checks</h3>
      <ul className="border-b border-line">
        {tool && (
          <Check name="Response" evaluation={tool}>
            {tool.details?.schema_valid === false ? 'Input does not match the expected schema. ' : ''}
            {tool.details?.http_status ? `HTTP status ${tool.details.http_status}. ` : ''}
            {tool.details?.error ?? ''}
            {!tool.details?.http_status && !tool.details?.error && tool.details?.schema_valid !== false && 'No errors in the response.'}
          </Check>
        )}
        {drift && (
          <Check name="Output matches input" evaluation={drift}>
            {typeof threshold === 'number' && typeof drift.score === 'number' ? (
              <>
                Similarity {drift.score.toFixed(2)}, needs {threshold.toFixed(2)} or more.
                <DriftScale score={drift.score} threshold={threshold} />
              </>
            ) : (
              drift.details?.note ?? drift.summary ?? 'No similarity score was recorded.'
            )}
            {typeof threshold === 'number' && drift.details?.note && <p className="mt-2">{drift.details.note}</p>}
          </Check>
        )}
        {judge && (
          <Check name="Review" evaluation={judge}>
            {judgeModel && /heuristic|built-in rules/.test(judgeModel)
              ? 'Judged by built-in rules. No model was called.'
              : judgeModel
                ? `Judged by ${judgeModel}.`
                : 'The reviewing model was not recorded.'}
            {typeof judge.score === 'number' && ` Score ${judge.score.toFixed(2)} out of 1.`}
          </Check>
        )}
      </ul>
    </section>
  );
};

export const NodeInspector: React.FC<NodeInspectorProps> = ({
  step,
  stepCount,
  noRewind,
  previous,
  verdict,
  belief,
  blame,
  isDevMode,
  onBack,
  onRewind,
  onCheckAgain,
}) => {
  const { span, tone } = step;
  const [isEditing, setIsEditing] = useState(false);

  const judge = evaluationOf(span, 'judge_llm');
  const explanation = explanationOf(span);
  const reasoning: string | undefined = judge?.details?.reasoning;
  const suggestedFix: string | undefined = judge?.details?.suggested_fix;
  const replayNote = REPLAY_NOTE[span.metadata?.replay];
  const canRewind = noRewind === null;

  const facts: [string, string][] = [
    ['Kind', KIND_LABEL[span.kind] ?? span.kind],
    ['Took', span.latency_ms > 0 ? formatDuration(span.latency_ms) : 'Not recorded'],
    ...(span.token_count > 0 ? ([['Tokens', span.token_count.toLocaleString()]] as [string, string][]) : []),
    ...(span.model_name ? ([['Model', span.model_name]] as [string, string][]) : []),
    ...(belief !== null ? ([['Chance of being the cause', asPercent(belief)]] as [string, string][]) : []),
    ...(blame !== null ? ([['Raised the risk of failing by', asPercent(blame)]] as [string, string][]) : []),
  ];

  const editButton = canRewind && (
    <button type="button" onClick={() => setIsEditing(true)} className="link">
      Edit and rewind
    </button>
  );

  return (
    <article className="space-y-7 px-6 pb-12 pt-6">
      <header>
        <button type="button" onClick={onBack} className="link mb-5 wide:hidden">
          Back to all steps
        </button>
        <p className="text-small text-soft">
          Step {step.number} of {stepCount}
        </p>
        <h2 className="break-words text-title font-bold">{stepName(span.name, isDevMode)}</h2>
        {verdict && <p className="mt-2 font-semibold">{verdict}</p>}
        {step.restarts && (
          <div className="mt-3">
            <p>
              Redone from here {plural(step.restarts.tried, 'time')}, failed {step.restarts.failed}
            </p>
            <Restarts restarts={step.restarts} className="mt-1" />
          </div>
        )}
        {!(step.restarts && tone === 'unchecked') && (
          <p className={`mt-2 flex items-center gap-2 font-semibold ${TONE_TEXT[tone]}`}>
            <ToneMark tone={tone} />
            {TONE_LABEL[tone]}
            {step.role === 'origin' && tone === 'failure' && belief === null && ', and the first to go wrong'}
          </p>
        )}
        {replayNote ? (
          <p className="mt-3 max-w-[65ch] bg-land-soft p-3">{replayNote}</p>
        ) : tone === 'held' ? (
          <p className="mt-3">This step was {span.status}.</p>
        ) : (
          explanation && <p className="mt-3 max-w-[65ch] break-words">{explanation}</p>
        )}
      </header>

      {suggestedFix && tone !== 'pass' && tone !== 'held' && (
        <section>
          <h3 className="font-semibold">What to try</h3>
          <p className="mt-1 max-w-[65ch]">{suggestedFix}</p>
        </section>
      )}

      {isEditing ? (
        <RewindEditor
          span={span}
          isDevMode={isDevMode}
          onCancel={() => setIsEditing(false)}
          onRewind={(input) => onRewind(span.id, input)}
        />
      ) : (
        !isDevMode &&
        canRewind && (
          <button type="button" onClick={() => setIsEditing(true)} className="btn">
            Edit the input and rewind
          </button>
        )
      )}
      {noRewind === 'no agent' && !isEditing && (
        <div className="max-w-[65ch] bg-mid p-3 text-small">
          <p>To rewind this run, its agent must be running. Right now it is not connected.</p>
          {isDevMode && (
            <p className="mt-1">
              Keep it running with <code className="font-code">serve_replays(client, recordings)</code>.
            </p>
          )}
          <button type="button" onClick={onCheckAgain} className="link mt-2">
            Check again
          </button>
        </div>
      )}
      {noRewind === 'running' && (
        <p className="text-small text-soft">You can rewind this step once the run is marked finished.</p>
      )}
      {noRewind === 'replay' && (
        <p className="text-small text-soft">To try another input, open this step in the original version.</p>
      )}

      {isDevMode && (
        <>
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1">
            {facts.map(([label, value]) => (
              <React.Fragment key={label}>
                <dt className="text-soft">{label}</dt>
                <dd className="break-words">{value}</dd>
              </React.Fragment>
            ))}
          </dl>
          {span.error_message && (
            <section>
              <h3 className="font-semibold">Error</h3>
              <pre className="mt-2 whitespace-pre-wrap break-words bg-sunk-soft p-3 font-code text-[0.8125rem] leading-5">
                {span.error_message}
              </pre>
            </section>
          )}
          {tone !== 'held' && <Checks span={span} />}
          {reasoning && reasoning !== explanation && tone !== 'held' && (
            <section>
              <h3 className="font-semibold">Reviewer's reasoning</h3>
              <p className="mt-1 max-w-[65ch] break-words">{reasoning}</p>
            </section>
          )}
          {!isEditing && (
            <Payload title="Input" value={span.input_data} previous={previous?.input_data} action={editButton} />
          )}
          <Payload title="Output" value={span.output_data} previous={previous?.output_data} />
        </>
      )}
    </article>
  );
};
