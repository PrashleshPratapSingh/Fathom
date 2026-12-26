import React, { useId, useState } from 'react';
import { RewindResponse, SpanResponse } from '../types/api';
import { errorText, rewindStep } from '../utils/api';
import { stepName, toJson } from '../utils/format';

interface RewindEditorProps {
  span: SpanResponse;
  runId: string;
  isDevMode: boolean;
  onCancel: () => void;
  onRewound: (result: RewindResponse) => void;
}

const asText = (value: unknown) => (typeof value === 'string' ? value : toJson(value));

function parseObject(text: string): Record<string, unknown> {
  const value = JSON.parse(text);
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('The input must be a JSON object, like { "query": "text" }.');
  }
  return value;
}

/** Edits a step's input and rewinds the run from there. One JSON box for developers, one field per value otherwise. */
export const RewindEditor: React.FC<RewindEditorProps> = ({ span, runId, isDevMode, onCancel, onRewound }) => {
  const id = useId();
  const entries = Object.entries(span.input_data ?? {});
  const [json, setJson] = useState(() => toJson(span.input_data));
  const [fields, setFields] = useState<Record<string, string>>(() =>
    Object.fromEntries(entries.map(([key, value]) => [key, asText(value)])),
  );
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const readInput = (): Record<string, unknown> => {
    if (isDevMode) {
      try {
        return parseObject(json);
      } catch (e) {
        throw new Error(e instanceof SyntaxError ? `This is not valid JSON: ${e.message}` : (e as Error).message);
      }
    }
    return Object.fromEntries(
      entries.map(([key, original]) => {
        if (typeof original === 'string') return [key, fields[key]];
        try {
          return [key, JSON.parse(fields[key])];
        } catch {
          throw new Error(`"${stepName(key, false)}" needs to keep its format, for example ${JSON.stringify(original)}.`);
        }
      }),
    );
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    let input: Record<string, unknown>;
    try {
      input = readInput();
    } catch (e) {
      setError((e as Error).message);
      return;
    }
    setIsSending(true);
    try {
      onRewound(await rewindStep(runId, span.id, input));
    } catch (e) {
      setError(errorText(e));
      setIsSending(false);
    }
  };

  return (
    <form onSubmit={submit} className="border-2 border-ink p-4">
      <h3 className="font-semibold">Edit the input and rewind</h3>
      <p className="mt-1 text-small">
        This makes a new version of the run and keeps the original.{' '}
        {span.kind === 'llm_call'
          ? 'The model call runs again with your input.'
          : 'This step keeps its old output, because only model calls run again.'}{' '}
        Later steps are copied, not run again.
      </p>

      <div className="mt-4 space-y-3">
        {isDevMode || entries.length === 0 ? (
          <textarea
            aria-label="Step input as JSON"
            aria-describedby={error ? `${id}-error` : undefined}
            autoFocus
            spellCheck={false}
            rows={Math.min(18, Math.max(6, json.split('\n').length + 1))}
            value={json}
            onChange={(e) => setJson(e.target.value)}
            className="field font-code text-[0.8125rem] leading-5"
          />
        ) : (
          entries.map(([key], i) => (
            <div key={key}>
              <label htmlFor={`${id}-${key}`} className="mb-1 block text-small font-semibold">
                {stepName(key, false)}
              </label>
              <textarea
                id={`${id}-${key}`}
                autoFocus={i === 0}
                rows={Math.min(6, Math.max(1, Math.ceil(fields[key].length / 48), fields[key].split('\n').length))}
                value={fields[key]}
                onChange={(e) => setFields({ ...fields, [key]: e.target.value })}
                className="field"
              />
            </div>
          ))
        )}
      </div>

      {error && (
        <p id={`${id}-error`} role="alert" className="mt-3 break-words text-small font-semibold text-flare-text">
          {error}
        </p>
      )}
      <div className="mt-4 flex gap-3">
        <button type="submit" disabled={isSending} className="btn btn-main">
          {isSending ? 'Rewinding' : 'Rewind from here'}
        </button>
        <button type="button" onClick={onCancel} disabled={isSending} className="btn">
          Cancel
        </button>
      </div>
    </form>
  );
};
