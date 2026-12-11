export type ModelProvider = "stepfun" | "custom";

export interface ModelProfile {
  id: string;
  name: string;
  provider: ModelProvider;
  base_url: string | null;
  model: string;
  configured: boolean;
}

export interface ModelProfileDraft {
  name: string;
  provider: ModelProvider;
  base_url: string;
  api_key: string;
  model: string;
}

export type RunStatus = "queued" | "running" | "retry_wait" | "succeeded" | "partial" | "failed";

export interface ResearchAttachment {
  name: string;
  kind: "document" | "image";
  size: number;
}

export interface ResearchRun {
  id: string;
  status: RunStatus;
  task: string;
  title: string | null;
  pinned: boolean;
  profile_id: string;
  usage: { steps: number; model_calls: number; tool_calls: number };
  budget: { max_steps: number; max_model_calls: number; max_tool_calls: number; wall_seconds: number };
  created_at: number | string;
  updated_at: number | string;
  report_available: boolean;
  attachments?: ResearchAttachment[];
  reason?: string | null;
}

export interface ResearchEvent {
  seq: number;
  type: string;
  stage: string;
  message: string;
  created_at?: number | string;
  attempt?: number;
  action_id?: string;
  duration_ms?: number;
  error_code?: string;
  model?: string;
  tool?: string;
  usage?: {
    prompt_tokens?: number;
    completion_tokens?: number;
    total_tokens?: number;
  };
}

export interface SourceReadSettings {
  max_sources: number;
  timeout_seconds: number;
}

export interface SourceReadOptions {
  defaults: SourceReadSettings;
  limits: Record<keyof SourceReadSettings, { min: number; max: number }>;
  search_backend: "github" | "brave";
}

export interface ResearchProgress {
  read_settings: SourceReadSettings;
  plan: {
    version: number;
    subjects: string[];
    dimensions: string[];
    questions: string[];
    reason: string;
    candidate_sources?: Record<string, string>;
  } | null;
  sources: {
    id: string;
    title: string;
    url: string;
    fetched_at: number | string;
    excerpts: { id: string; text: string }[];
  }[];
  findings: {
    id: string;
    subject: string;
    dimension: string;
    claim: string;
    citations: { source_id: string; excerpt_id: string }[];
  }[];
  source_count: number;
  finding_count: number;
}
