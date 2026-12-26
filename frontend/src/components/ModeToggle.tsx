import React from 'react';

interface SegmentedProps<T extends string> {
  label: string;
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
}

/** A row of mutually exclusive choices. Used for the reading mode, the view and the run version. */
export function Segmented<T extends string>({ label, value, options, onChange }: SegmentedProps<T>) {
  return (
    <div role="group" aria-label={label} className="flex max-w-full overflow-x-auto rounded border border-ink">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
          className={`shrink-0 whitespace-nowrap px-3 py-1.5 text-small font-semibold -outline-offset-2 focus-visible:outline-offset-[-4px] ${
            option.value === value ? 'bg-ink text-white focus-visible:outline-white' : 'hover:bg-water-light'
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

interface ModeToggleProps {
  isDevMode: boolean;
  onToggle: (isDevMode: boolean) => void;
}

export const ModeToggle: React.FC<ModeToggleProps> = ({ isDevMode, onToggle }) => (
  <Segmented
    label="Reading mode"
    value={isDevMode ? 'developer' : 'plain'}
    options={[
      { value: 'plain', label: 'Plain language' },
      { value: 'developer', label: 'Developer' },
    ]}
    onChange={(mode) => onToggle(mode === 'developer')}
  />
);
