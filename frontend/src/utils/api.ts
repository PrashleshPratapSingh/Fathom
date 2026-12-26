import axios from 'axios';
import { DagResponse, RewindResponse, RunResponse } from '../types/api';

const http = axios.create({ baseURL: '/api/v1' });

export const getRuns = () => http.get<RunResponse[]>('/runs').then((r) => r.data);

export const getDag = (runId: string) => http.get<DagResponse>(`/runs/${runId}/dag`).then((r) => r.data);

export const checkRun = (runId: string) => http.post(`/runs/${runId}/evaluate`).then(() => undefined);

export const rewindStep = (runId: string, spanId: string, input: Record<string, unknown>) =>
  http
    .post<RewindResponse>(`/runs/${runId}/rewind`, { span_id: spanId, mutated_input: input, re_execute: true })
    .then((r) => r.data);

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
