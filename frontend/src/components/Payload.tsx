import React, { useEffect, useRef, useState } from 'react';
import { diffLines } from '../utils/diff';
import { toJson } from '../utils/format';

interface PayloadProps {
  title: string;
  value: unknown;
  /** When given, changed lines are marked against this earlier value. */
  previous?: unknown;
  action?: React.ReactNode;
}

const PREVIEW_LINES = 16;

function hang(line: string): React.CSSProperties {
  const depth = line.length - line.trimStart().length + 4;
  return { paddingLeft: `${depth + 1}ch`, textIndent: `-${depth}ch` };
}

/** A block of JSON with copy, folding and, for rewound steps, what changed. */
export const Payload: React.FC<PayloadProps> = ({ title, value, previous, action }) => {
  const [copy, setCopy] = useState<'idle' | 'done' | 'failed'>('idle');
  const [isOpen, setIsOpen] = useState(false);
  const timer = useRef<number>();
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const text = toJson(value);
  const changes = previous === undefined ? null : diffLines(toJson(previous), text);
  const lines = changes ?? text.split('\n').map((line) => ({ kind: 'same' as const, text: line }));
  const shown = isOpen ? lines : lines.slice(0, PREVIEW_LINES);

  const copyText = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopy('done');
    } catch {
      setCopy('failed');
    }
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setCopy('idle'), 2000);
  };

  return (
    <section>
      <div className="flex items-baseline justify-between gap-4">
        <h3 className="font-semibold">{title}</h3>
        <div className="flex gap-4">
          {action}
          <button type="button" onClick={copyText} className="link">
            {copy === 'done' ? 'Copied' : copy === 'failed' ? 'Copy blocked' : 'Copy'}
          </button>
        </div>
      </div>
      {previous !== undefined && (
        <p className="mt-1 text-small text-ink-soft">
          {changes ? 'Changes from the step this was rewound from are marked.' : 'Same as the step this was rewound from.'}
        </p>
      )}
      <pre className="mt-2 overflow-x-auto whitespace-pre-wrap break-words bg-water-light py-3 font-code text-[0.8125rem] leading-5">
        {shown.map((line, i) => (
          <span
            key={i}
            // Wrapped lines hang under their own key instead of falling back to the margin.
            style={hang(line.text)}
            className={`block pr-3 ${
              line.kind === 'added' ? 'bg-water' : line.kind === 'removed' ? 'bg-white text-ink-soft' : ''
            }`}
          >
            {line.kind === 'added' ? '+ ' : line.kind === 'removed' ? '- ' : '  '}
            {line.text}
          </span>
        ))}
      </pre>
      {lines.length > PREVIEW_LINES && (
        <button type="button" onClick={() => setIsOpen(!isOpen)} className="link mt-2">
          {isOpen ? 'Show less' : `Show all ${lines.length} lines`}
        </button>
      )}
    </section>
  );
};
