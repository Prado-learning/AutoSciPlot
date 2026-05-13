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
