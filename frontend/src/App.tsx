import React, { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { DepthChart } from './components/DepthChart';
import { ModeToggle, Segmented } from './components/ModeToggle';
import { NodeInspector } from './components/NodeInspector';
import { RunList } from './components/RunList';
import { DagResponse, RewindResponse, RunResponse } from './types/api';
import { checkRun, errorText, getDag, getRuns } from './utils/api';
import { stepName } from './utils/format';
import { buildVersions, describeVersion } from './utils/trace';

const DagCanvas = lazy(() => import('./components/DagCanvas'));

type View = 'timeline' | 'graph';
type Pane = 'runs' | 'run' | 'step';

const MODE_KEY = 'fathom.mode';

/** Run, version, step and view live in the address bar, so a finding can be shared as a link. */
function readUrl() {
  const params = new URLSearchParams(window.location.search);
  return {
    runId: params.get('run'),
    versionId: params.get('version') ?? 'original',
    stepId: params.get('step'),
    view: (params.get('view') === 'graph' ? 'graph' : 'timeline') as View,
  };
}

function readMode(): boolean {
  try {
    return localStorage.getItem(MODE_KEY) !== 'plain';
  } catch {
    return true;
  }
}

export function App() {
  const [initial] = useState(readUrl);
  const [runs, setRuns] = useState<RunResponse[]>([]);
  const [runId, setRunId] = useState(initial.runId);
  const [versionId, setVersionId] = useState(initial.versionId);
  const [stepId, setStepId] = useState(initial.stepId);
  const [view, setView] = useState<View>(initial.view);
  const [pane, setPane] = useState<Pane>(initial.stepId ? 'step' : initial.runId ? 'run' : 'runs');
  const [isDevMode, setIsDevMode] = useState(readMode);

  const [dag, setDag] = useState<DagResponse | null>(null);
  const [isLoadingRuns, setIsLoadingRuns] = useState(true);
  const [isChecking, setIsChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const latestRequest = useRef(0);

  const loadRuns = useCallback(async () => {
    try {
      const list = await getRuns();
      setRuns(list);
      setRunId((current) => current ?? (list.find((r) => r.status === 'failed') ?? list[0])?.id ?? null);
      return true;
    } catch (e) {
      setError(errorText(e));
      return false;
    } finally {
      setIsLoadingRuns(false);
    }
  }, []);

  const loadDag = useCallback(async (id: string) => {
    const request = ++latestRequest.current;
    try {
      const next = await getDag(id);
      // Ignore answers that arrive after another run was opened.
      if (request === latestRequest.current) setDag(next);
      return true;
    } catch (e) {
      if (request === latestRequest.current) setError(errorText(e));
      return false;
    }
  }, []);

  useEffect(() => {
    loadRuns();
  }, [loadRuns]);

  useEffect(() => {
    if (runId) loadDag(runId);
  }, [runId, loadDag]);

  const refresh = async () => {
    setError(null);
    await Promise.all([loadRuns(), runId ? loadDag(runId) : true]);
  };

  const openDag = dag && dag.run.id === runId ? dag : null;
  const versions = useMemo(() => (openDag ? buildVersions(openDag) : []), [openDag]);
  const version = versions.find((v) => v.id === versionId) ?? versions[0] ?? null;
  // With nothing chosen, show the step to look at first.
  const step =
    version?.steps.find((s) => s.span.id === stepId) ?? version?.origin ?? version?.steps[0] ?? null;

  useEffect(() => {
    const params = new URLSearchParams();
    if (runId) params.set('run', runId);
    if (versionId !== 'original') params.set('version', versionId);
    if (stepId) params.set('step', stepId);
    if (view !== 'timeline') params.set('view', view);
    const query = params.toString();
    window.history.replaceState(null, '', query ? `?${query}` : window.location.pathname);
  }, [runId, versionId, stepId, view]);

  const selectRun = (id: string) => {
    setPane('run');
    if (id === runId) return;
    setRunId(id);
    setVersionId('original');
    setStepId(null);
    setNotice(null);
    setError(null);
  };

  const selectStep = useCallback((id: string) => {
    setStepId(id);
    setPane('step');
  }, []);

  const selectVersion = (id: string) => {
    setVersionId(id);
    setStepId(null);
    setNotice(null);
  };

  const changeMode = (next: boolean) => {
    setIsDevMode(next);
    try {
      localStorage.setItem(MODE_KEY, next ? 'developer' : 'plain');
    } catch {
      // Private windows can refuse storage; the choice then lasts for this visit.
    }
  };

  const checkSteps = async () => {
    if (!runId) return;
    setIsChecking(true);
    setError(null);
    try {
      await checkRun(runId);
      await loadDag(runId);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setIsChecking(false);
    }
  };

  const showRewind = async (result: RewindResponse) => {
    if (!runId) return;
    await Promise.all([loadDag(runId), loadRuns()]);
    setVersionId(result.rewind_group_id);
    setStepId(result.rewound_span_id);
    const held = result.downstream_pending_confirmation.length;
    setNotice(
      `New version made. The original is unchanged.${
        held ? ` ${held === 1 ? '1 later step is' : `${held} later steps are`} on hold because running it could change something outside the agent.` : ''
      }`,
    );
  };

  const finding = version && describeVersion(version, (span) => stepName(span.name, isDevMode));
  // On a phone, an empty list would hide the message that says why it is empty.
  const shownPane = !isLoadingRuns && runs.length === 0 ? 'run' : pane;
  const canCheck = version?.steps.some((s) => s.tone === 'unchecked') ?? false;
  const byId = useMemo(() => new Map(openDag?.spans.map((s) => [s.id, s])), [openDag]);

  return (
    <div className="flex h-full overflow-hidden">
      <nav
        aria-label="Runs"
        className={`w-full shrink-0 split:block split:w-72 ${shownPane === 'runs' ? '' : 'hidden'}`}
      >
        <RunList runs={runs} selectedRunId={runId} onSelectRun={selectRun} isLoading={isLoadingRuns} hasError={error !== null} />
      </nav>

      <main
        className={`min-w-0 flex-1 flex-col overflow-y-auto wide:flex ${
          shownPane === 'run' ? 'flex' : shownPane === 'runs' ? 'hidden split:flex' : 'hidden'
        }`}
      >
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 pt-5 split:px-8 split:pt-6">
          <button type="button" onClick={() => setPane('runs')} className="link split:hidden">
            All runs
          </button>
          <p className="hidden min-w-0 flex-1 truncate split:block">{openDag?.run.name}</p>
          <div className="flex items-center gap-4">
            <button type="button" onClick={refresh} className="link">
              Refresh
            </button>
            <ModeToggle isDevMode={isDevMode} onToggle={changeMode} />
          </div>
        </div>

        {error && (
          <div role="alert" className="mx-5 mt-5 flex flex-wrap items-center justify-between gap-3 bg-flare-light p-4 split:mx-8">
            <p>{error}</p>
            <button type="button" onClick={refresh} className="btn">
              Try again
            </button>
          </div>
        )}

        {version && finding ? (
          <div className="flex flex-1 flex-col px-5 pb-12 pt-6 split:px-8 split:pt-8">
            <p className="mb-2 split:hidden">{openDag!.run.name}</p>
            <h2 className="max-w-[40ch] break-words text-headline font-bold [text-wrap:balance]">
              {finding.headline}
            </h2>
            {finding.detail && <p className="mt-2 max-w-[65ch]">{finding.detail}</p>}
            {version.origin && version.steps.length > 8 && view === 'timeline' && (
              <button
                type="button"
                className="link mt-3 self-start"
                onClick={() => {
                  setStepId(version.origin!.span.id);
                  document.getElementById(`step-${version.origin!.number}`)?.scrollIntoView({ block: 'center' });
                }}
              >
                Show step {version.origin.number}
              </button>
            )}
            {canCheck && (
              <button type="button" onClick={checkSteps} disabled={isChecking} className="btn btn-main mt-4 self-start">
                {isChecking ? 'Checking steps' : 'Check steps'}
              </button>
            )}
            <div role="status">{notice && <p className="mt-4 bg-water-light p-3">{notice}</p>}</div>

            {version.steps.length > 0 && (
              <>
                <div className="mb-6 mt-7 flex flex-wrap items-center gap-3">
                  <Segmented
                    label="View"
                    value={view}
                    options={[
                      { value: 'timeline', label: 'Timeline' },
                      { value: 'graph', label: 'Graph' },
                    ]}
                    onChange={setView}
                  />
                  {versions.length > 1 && (
                    <Segmented
                      label="Version"
                      value={version.id}
                      options={versions.map((v) => ({ value: v.id, label: v.label }))}
                      onChange={selectVersion}
                    />
                  )}
                </div>
                {view === 'graph' ? (
                  <div className="min-h-[420px] flex-1">
                    <Suspense fallback={<p>Loading graph</p>}>
                      <DagCanvas
                        version={version}
                        selectedId={step?.span.id ?? null}
                        isDevMode={isDevMode}
                        onSelect={selectStep}
                      />
                    </Suspense>
                  </div>
                ) : (
                  <DepthChart
                    version={version}
                    selectedId={step?.span.id ?? null}
                    isDevMode={isDevMode}
                    onSelect={selectStep}
                  />
                )}
              </>
            )}
          </div>
        ) : (
          !error && (
            <div className="px-5 pt-8 split:px-8">
              {isLoadingRuns || runId ? (
                <p>Loading run</p>
              ) : (
                <>
                  <h2 className="text-headline font-bold">No runs yet</h2>
                  <p className="mt-2 max-w-[65ch]">
                    Runs show up here when an agent traced with Fathom finishes a step. To look around first, load the
                    three example runs from the backend folder:
                  </p>
                  <pre className="mt-4 inline-block bg-water-light px-4 py-3 font-code text-[0.8125rem]">
                    python seed_mock_data.py
                  </pre>
                </>
              )}
            </div>
          )
        )}
      </main>

      {step && version && openDag && (
        <aside
          aria-label="Step details"
          className={`min-w-0 flex-1 overflow-y-auto border-rule wide:block wide:w-[26.5rem] wide:flex-none wide:border-l ${
            pane === 'step' ? '' : 'hidden'
          }`}
        >
          <NodeInspector
            key={step.span.id}
            step={step}
            stepCount={version.steps.length}
            run={openDag.run}
            previous={step.span.origin_span_id ? byId.get(step.span.origin_span_id) ?? null : null}
            isDevMode={isDevMode}
            onBack={() => setPane('run')}
            onRewound={showRewind}
          />
        </aside>
      )}
    </div>
  );
}

export default App;
