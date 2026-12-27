import React from 'react';
import { Handle, Position } from '@xyflow/react';
import { DagNodeData } from '../utils/dagTransform';
import { formatDuration, stepName } from '../utils/format';
import { KIND_LABEL } from '../utils/trace';
import { ToneMark } from './ToneMark';

export const SpanNode: React.FC<{ data: DagNodeData }> = ({ data }) => {
  const { step, note, isDecisive, isHorizontal, isSelected, isDevMode, onSelect } = data;
  const ground =
    step.role === 'origin' ? (isDecisive ? 'bg-sunk text-on-sunk' : 'bg-land') : isSelected ? 'bg-shallow' : 'bg-deep';

  return (
    <div className="h-full w-full">
      <Handle type="target" position={isHorizontal ? Position.Left : Position.Top} isConnectable={false} className="!opacity-0" />
      <button
        type="button"
        aria-current={isSelected ? 'step' : undefined}
        onClick={() => onSelect(step.span.id)}
        className={`nopan flex h-full w-full flex-col justify-center border border-ink px-3 text-left ${ground} ${
          isSelected ? 'ring-2 ring-ink' : ''
        }`}
      >
        <span className="w-full truncate font-semibold">
          {step.number} {stepName(step.span.name, isDevMode)}
        </span>
        <span className="mt-1 flex w-full items-center gap-2 text-small">
          {step.role !== 'origin' && <ToneMark tone={step.tone} />}
          <span className="flex-1 truncate">{note}</span>
          <span>{isDevMode ? formatDuration(step.end - step.start) : KIND_LABEL[step.span.kind]}</span>
        </span>
      </button>
      <Handle type="source" position={isHorizontal ? Position.Right : Position.Bottom} isConnectable={false} className="!opacity-0" />
    </div>
  );
};
