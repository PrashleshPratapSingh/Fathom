/**
 * Fathom API Types and Shared Enums.
 * Strictly mirrors backend/app/enums.py and backend/app/schemas.py.
 */

export type SpanStatus = 
  | 'running'
  | 'completed'
  | 'failed'
  | 'rewound'
  | 'pending'
  | 'skipped'
  | 'cancelled';

export type SpanKind = 
  | 'llm_call'
  | 'tool_call'
  | 'retrieval'
  | 'processing'
  | 'agent_decision';

export type EvaluationPhase = 
  | 'tool_check'
  | 'semantic_drift'
  | 'judge_llm';

export type EvaluationVerdict = 
  | 'pass'
  | 'warning'
  | 'failure'
  | 'error';

export type RunStatus = 
  | 'running'
  | 'completed'
  | 'failed'
  | 'rewound';

export interface EvaluationResponse {
  id: string;
  span_id: string;
  phase: EvaluationPhase;
  verdict: EvaluationVerdict;
  score: number | null;
  details: Record<string, any>;
  summary: string | null;
  evaluator_version?: string | null;
  evaluator_model?: string | null;
  prompt_hash?: string | null;
  error_message?: string | null;
  created_at: string;
}

export interface SpanResponse {
  id: string;
  run_id: string;
  parent_span_id: string | null;
  name: str;
  kind: SpanKind;
  status: SpanStatus;
  input_data: Record<string, any>;
  output_data: Record<string, any>;
  error_message: string | null;
  latency_ms: number;
  token_count: number;
  model_name: string | null;
  metadata: Record<string, any>;
  started_at?: string | null;
  ended_at?: string | null;
  rewind_group_id?: string | null;
  rewind_depth?: number;
  origin_span_id?: string | null;
  side_effects?: string;
  cost_usd?: number | null;
  created_at: string;
  updated_at: string;
  evaluations: EvaluationResponse[];
  effective_verdict?: EvaluationVerdict | null;
  is_root_cause?: boolean;
  root_cause_type?: 'originating' | 'propagated' | null;
}

// Helper type alias
type str = string;

export interface RunResponse {
  id: string;
  name: string;
  status: RunStatus;
  total_tokens: number;
  total_latency_ms: number;
  metadata: Record<string, any>;
  has_rewinds: boolean;
  active_group_id: string | null;
  created_at: string;
  updated_at: string;
  span_count: number;
}

export interface SpanLinkResponse {
  id: string;
  run_id: string;
  from_span_id: string;
  to_span_id: string;
  link_type: string;
}

export interface RootCauseAttribution {
  /** Empty when replays showed that no single step decides the outcome. */
  span_id: string | null;
  /** `first_flag` is a guess from the recording; `replay` comes from running the agent again. */
  method: 'first_flag' | 'replay';
  proven: boolean;
  confidence: number | null;
  p_value: number | null;
  /** How often the run failed when this step was done again, and when it was kept. */
  fail_rate_redone: number | null;
  fail_rate_kept: number | null;
  replays: number;
  /** A step that writes, where replays had to stop. */
  blocked_by: string | null;
  /** Chance of being the cause, per step. */
  belief: Record<string, number>;
  /** Replays that restarted at each step: how many failed, and how many there were. Missing in older causes. */
  restarts?: Record<string, [number, number]>;
  /** How much each step raised the chance of failing, as far as the replays tell. Missing in older causes. */
  blame?: Record<string, number>;
  path: string[];
  explanation: string;
}

export interface DagResponse {
  run: RunResponse;
  spans: SpanResponse[];
  root_span_ids: string[];
  /** An agent process is connected that can run this again. */
  can_replay: boolean;
  links: SpanLinkResponse[];
  root_cause: RootCauseAttribution | null;
}

/** What replays found about one run, in short. No step means that no single one decided the failure. */
export interface CauseSummary {
  run_id: string;
  name: string;
  step: string | null;
  proven: boolean;
  confidence: number;
}

/** Many failed runs examined together with the SDK's `survey_failures`. */
export interface SurveyResponse {
  id: string;
  name: string;
  created_at: string;
  failures: number;
  repeat_rate: number;
  ceiling: number;
  ceiling_sure: number;
  replays: number;
  explanation: string;
  by_step: { name: string; blame: number; low: number; high: number; p_value: number; runs: number }[];
}

export interface ReplayState {
  id: string;
  status: 'queued' | 'running' | 'done' | 'failed';
  message: string | null;
  rewind_group_id: string | null;
  rewound_span_id: string | null;
}

export interface CheckProgress {
  running: boolean;
  checked: number;
  total: number;
  failed: number;
}
