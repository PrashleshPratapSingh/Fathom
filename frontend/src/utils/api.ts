import axios from 'axios';
import { CauseSummary, CheckProgress, DagResponse, ReplayState, RunResponse, SurveyResponse } from '../types/api';

const http = axios.create({ baseURL: '/api/v1' });

const KEY = 'fathom.key';

/** Sends the access key from now on, and remembers it on this device. */
export function setAccessKey(key: string) {
  http.defaults.headers.common.Authorization = `Bearer ${key}`;
  try {
    localStorage.setItem(KEY, key);
  } catch {
    // Private windows can refuse storage; the key then lasts for this visit.
  }
}

try {
  const stored = localStorage.getItem(KEY);
  if (stored) http.defaults.headers.common.Authorization = `Bearer ${stored}`;
} catch {
  // Without storage the server asks for the key again.
}

export const isLocked = (error: unknown) => axios.isAxiosError(error) && error.response?.status === 401;

export const getRuns = () => http.get<RunResponse[]>('/runs').then((r) => r.data);

export const getDag = (runId: string) => http.get<DagResponse>(`/runs/${runId}/dag`).then((r) => r.data);

export const getCauses = () => http.get<CauseSummary[]>('/causes').then((r) => r.data);

export const getSurveys = () => http.get<SurveyResponse[]>('/surveys').then((r) => r.data);

const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Checks all steps of a run, calling `onProgress` until every result is in. */
export async function checkRun(runId: string, onProgress: (progress: CheckProgress) => void): Promise<CheckProgress> {
  let { data: progress } = await http.post<CheckProgress>(`/runs/${runId}/evaluate`);
  while (progress.running) {
    onProgress(progress);
    await pause(700);
    progress = (await http.get<CheckProgress>(`/runs/${runId}/evaluate`)).data;
  }
  return progress;
}

const REPLAY_LIMIT_MS = 10 * 60_000;

/** Asks the agent to run again from a step on, and waits until it has. */
export async function rewindStep(runId: string, spanId: string, input: Record<string, unknown>): Promise<ReplayState> {
  let { data: replay } = await http.post<ReplayState>(`/runs/${runId}/rewind`, { span_id: spanId, mutated_input: input });
  const giveUpAt = Date.now() + REPLAY_LIMIT_MS;
  while (replay.status === 'queued' || replay.status === 'running') {
    if (Date.now() > giveUpAt) throw new Error('The agent is still running. Refresh later to see the new version.');
    await pause(500);
    replay = (await http.get<ReplayState>(`/replays/${replay.id}`)).data;
  }
  if (replay.status === 'failed') throw new Error(replay.message ?? 'The agent could not run again.');
  return replay;
}

export function errorText(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    // The dev proxy answers 500 with an empty body when nothing listens on port 8000.
    if (!error.response || (error.response.status >= 500 && !error.response.data)) {
      return 'The Fathom server is not answering. Start it on port 8000, then try again.';
    }
    return `The server answered with an error (${error.response.status}).`;
  }
  return error instanceof Error ? error.message : 'Something unexpected went wrong.';
}
