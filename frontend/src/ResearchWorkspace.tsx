import { ArrowUpRight, ClipboardList, Download, Loader2, Search, Settings2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import { getResearchEvents, getResearchReport, getResearchRun, listModelProfiles, listResearchRuns, researchReportUrl, submitResearch } from "./api";
import ModelProfileDialog from "./ModelProfileDialog";
import type { ModelProfile, ResearchEvent, ResearchRun, RunStatus } from "./types";

const sampleTask = "调研主流 Agent Harness 框架。先检索并根据公开证据选出有代表性的框架，说明为什么纳入，再比较其核心组件、执行循环、工具调用和上下文管理，生成带来源的 Markdown 报告。";
const statusLabels: Record<RunStatus, string> = {
  queued: "排队中",
  running: "执行中",
  retry_wait: "等待重试",
  succeeded: "已完成",
  partial: "部分完成",
  failed: "失败"
};
const stageLabels: Record<string, string> = {
  queue: "调度",
  planning: "规划",
  decision: "决策",
  model: "模型",
  tool: "工具",
  report: "报告",
  recovery: "恢复",
  runtime: "运行"
};

const timeFormatter = new Intl.DateTimeFormat("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
const traceTimeFormatter = new Intl.DateTimeFormat("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });

function formatTime(value: number | string, formatter = timeFormatter): string {
  const date = new Date(typeof value === "number" ? value * 1000 : value);
  return Number.isNaN(date.getTime()) ? "" : formatter.format(date);
}

function errorMessage(cause: unknown, fallback: string): string {
  if (cause instanceof TypeError) return "无法连接 AutoSciPlot 后端，请检查服务是否已启动。";
  return cause instanceof Error ? cause.message : fallback;
}

function RunBadge({ status }: { status: RunStatus }) {
  return <span className={`run-badge run-badge-${status}`}>{statusLabels[status] ?? status}</span>;
}

function hasFinished(status: RunStatus): boolean {
  return status === "succeeded" || status === "partial" || status === "failed";
}

function ReportPreview({ runId }: { runId: string }) {
  const [report, setReport] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getResearchReport(runId, controller.signal).then(
      (markdown) => {
        if (!controller.signal.aborted) setReport(markdown);
      },
      (cause) => {
        if (!controller.signal.aborted) setError(errorMessage(cause, "无法读取研究报告。"));
      }
    );
    return () => controller.abort();
  }, [runId]);

  return (
    <section className="research-result" aria-labelledby="research-result-title">
      <h3 id="research-result-title">研究结果</h3>
      {error ? <p className="inline-error" role="alert">{error}</p> : report == null ? (
        <p role="status">正在读取报告…</p>
      ) : (
        <div className="research-result-content" tabIndex={0} role="region" aria-label="Markdown 研究报告">
          <pre>{report}</pre>
        </div>
      )}
    </section>
  );
}

function RunDetails({ run, events, error, profileName, active }: { run: ResearchRun; events: ResearchEvent[]; error: string | null; profileName: string; active: boolean }) {
  return (
    <>
      <header className="research-trace-header">
        <div>
          <div className="research-trace-title">
            <h2 id="research-trace-title">执行记录</h2>
            <RunBadge status={run.status} />
          </div>
          <p>{run.task}</p>
        </div>
        {run.report_available ? (
          <a className="secondary-button report-download" href={researchReportUrl(run.id)} download="report.md">
            <Download size={16} aria-hidden="true" /> 下载 Markdown
          </a>
        ) : null}
      </header>

      <div className="research-trace-metadata">
        <span>{profileName}</span>
        <code title="任务 ID">{run.id}</code>
        <span>{formatTime(run.created_at)}</span>
      </div>

      <dl className="research-usage">
        <div><dt>决策</dt><dd>{run.usage.steps}<span> / {run.budget.max_steps}</span></dd></div>
        <div><dt>模型请求</dt><dd>{run.usage.model_calls}<span> / {run.budget.max_model_calls}</span></dd></div>
        <div><dt>工具请求</dt><dd>{run.usage.tool_calls}<span> / {run.budget.max_tool_calls}</span></dd></div>
      </dl>

      {run.reason ? <p className={run.status === "failed" ? "inline-error" : "research-reason"}>{run.reason}</p> : null}
      {error ? <p className="inline-error" role="alert">{error}</p> : null}
      {active && run.report_available ? <ReportPreview key={`${run.id}:${run.updated_at}`} runId={run.id} /> : null}

      {events.length > 0 ? (
        <ol className="trace-events" reversed aria-label="任务事件，最新在前">
          {[...events].reverse().map((event) => (
            <li key={event.seq}>
              <span className="trace-dot" aria-hidden="true" />
              <div>
                <div className="trace-event-header">
                  <span className="trace-stage">{stageLabels[event.stage] ?? event.stage}</span>
                  <code>{event.type}</code>
                  {event.created_at ? <time>{formatTime(event.created_at, traceTimeFormatter)}</time> : null}
                </div>
                <p>{event.message}</p>
                {event.tool || event.model || event.attempt != null || event.duration_ms != null || event.error_code ? (
                  <div className="trace-event-details">
                    {event.tool ? <code>{event.tool}</code> : null}
                    {event.model ? <code>{event.model}</code> : null}
                    {event.attempt != null ? <span>尝试 {event.attempt}</span> : null}
                    {event.duration_ms != null ? <span>{Math.round(event.duration_ms)} ms</span> : null}
                    {event.error_code ? <code>{event.error_code}</code> : null}
                  </div>
                ) : null}
              </div>
            </li>
          ))}
        </ol>
      ) : <p className="trace-waiting" role="status">等待执行记录…</p>}
    </>
  );
}

const pollInterval = 2500;

export default function ResearchWorkspace({ active }: { active: boolean }) {
  const addModelButton = useRef<HTMLButtonElement>(null);
  const [profiles, setProfiles] = useState<ModelProfile[] | null>(null);
  const [profileError, setProfileError] = useState<string | null>(null);
  const [profileRevision, refreshProfiles] = useState(0);
  const [profileId, setProfileId] = useState("stepfun");
  const [showModelDialog, setShowModelDialog] = useState(false);
  const [task, setTask] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [runs, setRuns] = useState<ResearchRun[] | null>(null);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(null);
  const [run, setRun] = useState<ResearchRun | null>(null);
  const [events, setEvents] = useState<ResearchEvent[]>([]);
  const [traceError, setTraceError] = useState<string | null>(null);
  const listedRun = runs?.find((item) => item.id === runId);
  const terminalRevision = listedRun && hasFinished(listedRun.status) ? listedRun.updated_at : null;

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    listModelProfiles(controller.signal).then(
      (items) => {
        if (controller.signal.aborted) return;
        setProfiles(items);
        setProfileError(null);
        setProfileId((current) =>
          items.find((item) => item.id === current && item.configured)?.id
            ?? items.find((item) => item.provider === "stepfun" && item.configured)?.id
            ?? items.find((item) => item.configured)?.id
            ?? items[0]?.id
            ?? "stepfun"
        );
      },
      (cause) => {
        if (!controller.signal.aborted) setProfileError(errorMessage(cause, "无法加载模型配置。"));
      }
    );
    return () => controller.abort();
  }, [active, profileRevision]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    let timer: number;
    async function loadRuns() {
      try {
        const items = await listResearchRuns(controller.signal);
        if (controller.signal.aborted) return;
        setRuns(items);
        setRunsError(null);
        setRunId((selected) => selected ?? items[0]?.id ?? null);
      } catch (cause) {
        if (!controller.signal.aborted) setRunsError(errorMessage(cause, "无法获取任务列表。"));
      }
      if (!controller.signal.aborted) timer = window.setTimeout(loadRuns, pollInterval);
    }
    void loadRuns();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [active]);

  useEffect(() => {
    if (!active || !runId) return;
    const id = runId;
    const controller = new AbortController();
    let timer: number;
    let after = 0;
    setRun(null);
    setEvents([]);
    setTraceError(null);
    async function loadTrace() {
      try {
        const nextRun = await getResearchRun(id, controller.signal);
        const nextEvents = await getResearchEvents(id, after, controller.signal);
        if (controller.signal.aborted) return;
        setRun(nextRun);
        setTraceError(null);
        if (nextEvents.length) {
          after = nextEvents[nextEvents.length - 1].seq;
          setEvents((previous) => [...previous, ...nextEvents]);
        }
        if (hasFinished(nextRun.status) && nextEvents.length === 0) return;
      } catch (cause) {
        if (!controller.signal.aborted) setTraceError(errorMessage(cause, "无法获取执行记录。"));
      }
      if (!controller.signal.aborted) timer = window.setTimeout(loadTrace, pollInterval);
    }
    void loadTrace();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [active, runId, terminalRevision]);

  const selectedProfile = profiles?.find((profile) => profile.id === profileId);
  const visibleRun = run?.id === runId ? run : null;
  const profileName = profiles?.find((profile) => profile.id === visibleRun?.profile_id)?.name ?? visibleRun?.profile_id;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedProfile?.configured || submitting) return;
    const brief = task.trim();
    if (brief.length < 5) {
      setSubmitError("请至少输入 5 个字符描述研究任务。");
      return;
    }
    setSubmitting(true);
    setSubmitError(null);
    try {
      const created = await submitResearch(brief, selectedProfile.id);
      setRuns((previous) => [created, ...(previous ?? []).filter((item) => item.id !== created.id)]);
      setRunId(created.id);
      setTask("");
    } catch (cause) {
      setSubmitError(errorMessage(cause, "提交任务失败，请重试。"));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="workspace research-workspace">
      <div className="research-controls">
        <section className="panel research-compose" aria-labelledby="new-research-title">
          <header className="research-panel-header">
            <h1 id="new-research-title">研究任务</h1>
            <button
              type="button"
              className="secondary-button add-model-button"
              ref={addModelButton}
              onClick={() => setShowModelDialog(true)}
            >
              <Settings2 size={16} aria-hidden="true" /> 模型设置
            </button>
          </header>

          <form className="research-form" onSubmit={handleSubmit} aria-busy={submitting}>
            <label className="field">
              <span>研究目标</span>
              <textarea
                rows={5}
                minLength={5}
                maxLength={8000}
                required
                value={task}
                placeholder="描述要研究的问题、比较维度和期望产物"
                onChange={(event) => {
                  setTask(event.target.value);
                  setSubmitError(null);
                }}
              />
            </label>
            <button type="button" className="text-button example-button" onClick={() => { setTask(sampleTask); setSubmitError(null); }}>
              填入示例任务 <ArrowUpRight size={14} aria-hidden="true" />
            </button>

            <label className="field">
              <span>研究模型</span>
              <select
                value={profileId}
                onChange={(event) => {
                  setProfileId(event.target.value);
                  setSubmitError(null);
                }}
                aria-describedby="research-model-help"
              >
                {!profiles?.length ? <option value="stepfun">StepFun</option> : null}
                {profiles?.map((profile) => (
                  <option key={profile.id} value={profile.id}>
                    {profile.name} · {profile.model}{profile.configured ? "" : "（待配置）"}
                  </option>
                ))}
              </select>
            </label>
            <div id="research-model-help" className="research-form-hint">
              {profileError ? (
                <><span role="alert">{profileError}</span> <button type="button" className="text-button" onClick={() => refreshProfiles((current) => current + 1)}>重新加载</button></>
              ) : !profiles ? "正在加载模型…"
                : !selectedProfile?.configured ? "请在模型设置中添加可用的研究模型 API Key。"
                : ""}
            </div>

            {submitError ? <p className="inline-error" role="alert">{submitError}</p> : null}
            <button type="submit" className="primary-button start-research-button" disabled={submitting || !selectedProfile?.configured} aria-describedby="research-model-help">
              {submitting ? <Loader2 className="spin" size={17} aria-hidden="true" /> : <Search size={17} aria-hidden="true" />}
              {submitting ? "正在提交…" : "开始研究"}
            </button>
          </form>
        </section>

        <section className="panel research-runs" aria-labelledby="research-runs-title">
          <header className="research-panel-header"><h2 id="research-runs-title">任务列表</h2></header>
          {runsError ? <p className="inline-error" role="alert">{runsError}</p> : null}
          {!runs && !runsError ? <p className="research-list-placeholder" role="status">正在加载任务…</p> : null}
          {runs?.length === 0 ? <p className="research-list-placeholder">暂无任务</p> : null}
          {runs?.length ? (
            <ul className="research-run-list">
              {runs.map((item) => (
                <li key={item.id}>
                  <button type="button" aria-pressed={runId === item.id} onClick={() => setRunId(item.id)}>
                    <span className="research-run-name">{item.task}</span>
                    <span className="research-run-meta"><span>{formatTime(item.created_at)}</span><RunBadge status={item.status} /></span>
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </section>
      </div>

      <section className="panel research-trace" aria-labelledby="research-trace-title">
        {visibleRun ? (
          <RunDetails run={visibleRun} events={events} error={traceError} profileName={profileName ?? visibleRun.profile_id} active={active} />
        ) : (
          <>
            <header className="research-trace-header"><h2 id="research-trace-title">执行记录</h2></header>
            <div className="research-trace-empty">
              <ClipboardList size={35} aria-hidden="true" />
              <p role={runId ? "status" : undefined}>{traceError ?? (runId ? "正在读取执行记录…" : "提交或选择一个任务后，可在此查看进度。")}</p>
            </div>
          </>
        )}
      </section>

      {showModelDialog ? (
        <ModelProfileDialog
          onClose={() => {
            setShowModelDialog(false);
            window.requestAnimationFrame(() => addModelButton.current?.focus());
          }}
          onSaved={(profile) => {
            setProfiles((current) => [...(current ?? []).filter((item) => item.id !== profile.id), profile]);
            setProfileId(profile.id);
            setSubmitError(null);
            refreshProfiles((current) => current + 1);
          }}
        />
      ) : null}
    </main>
  );
}
