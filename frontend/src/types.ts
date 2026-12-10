export type ProviderName = "mock" | "openai" | "claude" | "gemini" | "deepseek";

export type FigureIntent =
  | "research_figure"
  | "report_slide"
  | "schematic"
  | "method_workflow"
  | "data_story";

export type OutputFormat = "svg" | "png" | "pdf" | "pptx";

export interface FigureRequest {
  prompt: string;
  intent: FigureIntent;
  output_format: OutputFormat;
  provider: ProviderName;
  model?: string;
  audience: string;
  style: string;
  constraints: string[];
  data_context?: string;
}

export interface AgentStep {
  name: string;
  status: string;
  summary: string;
  metadata: Record<string, unknown>;
}

export interface FigureArtifact {
  id: string;
  filename: string;
  mime_type: string;
  content: string;
  metadata: Record<string, unknown>;
}

export interface FigureResponse {
  request_id: string;
  provider: ProviderName;
  model: string;
  summary: string;
  steps: AgentStep[];
  artifacts: FigureArtifact[];
  warnings: string[];
}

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

export interface ResearchRun {
  id: string;
  status: RunStatus;
  task: string;
  profile_id: string;
  usage: { steps: number; model_calls: number; tool_calls: number };
  budget: { max_steps: number; max_model_calls: number; max_tool_calls: number; wall_seconds: number };
  created_at: number | string;
  updated_at: number | string;
  report_available: boolean;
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
}
