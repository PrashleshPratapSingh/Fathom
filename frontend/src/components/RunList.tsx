import React, { useState } from 'react';
import { RunResponse, RunStatus } from '../types/api';
import { formatAge, formatDuration, plural } from '../utils/format';
import { Tone } from '../utils/trace';
import { ToneMark } from './ToneMark';

interface RunListProps {
  runs: RunResponse[];
  selectedRunId: string | null;
  onSelectRun: (runId: string) => void;
  isOverview: boolean;
  onOverview: () => void;
  isLoading: boolean;
  hasError: boolean;
}

type Filter = 'all' | 'failed' | 'rewound';

const STATUS: Record<RunStatus, { tone: Tone; label: string }> = {
  completed: { tone: 'pass', label: 'Finished' },
  failed: { tone: 'failure', label: 'Failed' },
  running: { tone: 'running', label: 'Running' },
  rewound: { tone: 'held', label: 'Rewound' },
};

export const RunList: React.FC<RunListProps> = ({ runs, selectedRunId, onSelectRun, isOverview, onOverview, isLoading, hasError }) => {
  const [filter, setFilter] = useState<Filter>('all');
  const [search, setSearch] = useState('');

  const matches: Record<Filter, (run: RunResponse) => boolean> = {
    all: () => true,
    failed: (run) => run.status === 'failed',
    rewound: (run) => run.has_rewinds,
  };
  const query = search.trim().toLowerCase();
  const visible = runs.filter((run) => matches[filter](run) && run.name.toLowerCase().includes(query));

  return (
    <div className="flex h-full flex-col bg-land">
      <div className="px-5 pb-4 pt-6">
        <h1 className="text-headline font-bold tracking-tight">Fathom</h1>
        <input
          type="search"
          aria-label="Search runs by name"
          placeholder="Search runs"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="field mt-5"
        />
        <div role="group" aria-label="Filter runs" className="mt-3 flex gap-4 text-small">
          {(['all', 'failed', 'rewound'] as Filter[]).map((key) => (
            <button
              key={key}
              type="button"
              aria-pressed={filter === key}
              onClick={() => setFilter(key)}
              className={`border-b-2 py-1 ${
                filter === key ? 'border-ink font-semibold' : 'border-transparent hover:border-soft'
              }`}
            >
              {key === 'all' ? 'All' : key === 'failed' ? 'Failed' : 'Rewound'} {runs.filter(matches[key]).length}
            </button>
          ))}
        </div>
      </div>

      <button
        type="button"
        aria-current={isOverview ? 'true' : undefined}
        onClick={onOverview}
        className={`px-5 py-3 text-left font-semibold focus-visible:outline-offset-[-3px] ${
          isOverview ? 'bg-deep' : 'hover:bg-tidal'
        }`}
      >
        All runs together
      </button>

      <div className="min-h-0 flex-1 overflow-y-auto pb-6">
        {visible.length > 0 ? (
          <ul>
            {visible.map((run) => {
              const isSelected = run.id === selectedRunId;
              const status = STATUS[run.status] ?? STATUS.running;
              return (
                <li key={run.id}>
                  <button
                    type="button"
                    aria-current={isSelected ? 'true' : undefined}
                    onClick={() => onSelectRun(run.id)}
                    className={`w-full px-5 py-3 text-left focus-visible:outline-offset-[-3px] ${
                      isSelected ? 'bg-deep' : 'hover:bg-tidal'
                    }`}
                  >
                    <span className="line-clamp-2 font-semibold">{run.name}</span>
                    <span className="mt-1 flex items-center gap-2 text-small">
                      <ToneMark tone={status.tone} />
                      <span>
                        {status.label}, {plural(run.span_count, 'step')}
                        {run.total_latency_ms > 0 && `, ${formatDuration(run.total_latency_ms)}`}
                      </span>
                    </span>
                    <span className="mt-0.5 block text-small">
                      {formatAge(run.created_at)}
                      {run.has_rewinds && ', includes rewinds'}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        ) : (
          <div className="px-5 pt-2 text-small">
            {isLoading ? (
              <p>Loading runs</p>
            ) : runs.length === 0 ? (
              <p>{hasError ? 'Runs could not be loaded.' : 'No runs yet.'}</p>
            ) : (
              <>
                <p>No runs match.</p>
                <button
                  type="button"
                  className="link mt-2 decoration-ink"
                  onClick={() => {
                    setSearch('');
                    setFilter('all');
                  }}
                >
                  Show all runs
                </button>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
