import type {
  FigureRequest,
  FigureResponse,
  ModelProfile,
  ModelProfileDraft,
  ResearchEvent,
  ResearchRun
} from "./types";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api";

export async function createFigure(payload: FigureRequest): Promise<FigureResponse> {
  const response = await fetch(`${API_BASE_URL}/figures`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json"
    },
    body: JSON.stringify(payload)
  });

  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `Request failed with status ${response.status}`);
  }

  return response.json();
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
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
  return response.json() as Promise<T>;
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

export function submitResearch(task: string, profileId: string): Promise<ResearchRun> {
  return post("/research/runs", { task, profile_id: profileId });
}

export function getResearchRun(id: string, signal?: AbortSignal): Promise<ResearchRun> {
  return request(`/research/runs/${encodeURIComponent(id)}`, { signal });
}

export function getResearchEvents(id: string, after: number, signal?: AbortSignal): Promise<ResearchEvent[]> {
  return request(`/research/runs/${encodeURIComponent(id)}/events?after=${after}`, { signal });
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
