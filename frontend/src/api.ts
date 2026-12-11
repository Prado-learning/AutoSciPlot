import type {
  ModelProfile,
  ModelProfileDraft,
  ResearchEvent,
  ResearchProgress,
  ResearchRun,
  SourceReadOptions,
  SourceReadSettings
} from "./types";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api";

async function requestResponse(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(`${API_BASE_URL}${path}`, init);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    if (typeof body?.detail === "string") {
      throw new Error(body.detail);
    }
    if (response.status === 422) {
      throw new Error("输入的配置或任务格式有误，请检查表单。");
    }
    throw new Error(`请求失败（HTTP ${response.status}）`);
  }
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await requestResponse(path, init)).json() as Promise<T>;
}

function post<T>(path: string, payload: object, signal?: AbortSignal): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal
  });
}

export function listModelProfiles(signal?: AbortSignal): Promise<ModelProfile[]> {
  return request("/model-profiles", { signal });
}

export function saveModelProfile(payload: ModelProfileDraft, signal?: AbortSignal): Promise<ModelProfile> {
  return post("/model-profiles", payload, signal);
}

export function testModelProfile(
  payload: ModelProfileDraft | { profile_id: string },
  signal?: AbortSignal
): Promise<{ ok: boolean; model: string }> {
  return post("/model-profiles/test", payload, signal);
}

export function listResearchRuns(signal?: AbortSignal): Promise<ResearchRun[]> {
  return request("/research/runs", { signal });
}

export function updateResearchHistory(
  id: string,
  changes: { title?: string | null; pinned?: boolean }
): Promise<ResearchRun> {
  return request(`/research/runs/${encodeURIComponent(id)}/history`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(changes)
  });
}

export async function deleteResearchHistory(id: string): Promise<void> {
  await requestResponse(`/research/runs/${encodeURIComponent(id)}/history`, { method: "DELETE" });
}

export function getSourceReadOptions(signal?: AbortSignal): Promise<SourceReadOptions> {
  return request("/research/read-settings", { signal });
}

export function submitResearch(
  task: string,
  profileId: string,
  readSettings?: Partial<SourceReadSettings>,
  files: File[] = []
): Promise<ResearchRun> {
  const payload = { task, profile_id: profileId, read_settings: readSettings };
  if (!files.length) return post("/research/runs", payload);
  const body = new FormData();
  body.set("payload", JSON.stringify(payload));
  for (const file of files) body.append("files", file);
  return request("/research/runs/with-files", { method: "POST", body });
}

export function getResearchRun(id: string, signal?: AbortSignal): Promise<ResearchRun> {
  return request(`/research/runs/${encodeURIComponent(id)}`, { signal });
}

export function getResearchProgress(id: string, signal?: AbortSignal): Promise<ResearchProgress> {
  return request(`/research/runs/${encodeURIComponent(id)}/progress`, { signal });
}

export function getResearchEvents(
  id: string,
  after: number,
  signal?: AbortSignal,
  limit = 200
): Promise<ResearchEvent[]> {
  return request(`/research/runs/${encodeURIComponent(id)}/events?after=${after}&limit=${limit}`, { signal });
}

export function researchReportUrl(id: string): string {
  return `${API_BASE_URL}/research/runs/${encodeURIComponent(id)}/report`;
}

export async function getResearchReport(id: string, signal?: AbortSignal): Promise<string> {
  const response = await fetch(researchReportUrl(id), { signal, cache: "no-store" });
  if (!response.ok) throw new Error(`无法读取研究报告（HTTP ${response.status}）。`);
  const markdown = await response.text();
  if (!markdown.trim()) throw new Error("这条任务的研究报告为空。");
  return markdown;
}
