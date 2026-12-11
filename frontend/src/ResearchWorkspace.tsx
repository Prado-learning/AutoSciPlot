import { ArrowUp, ArrowUpRight, Download, FileText, Image, Loader2, Plus, Settings2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";

import { getResearchEvents, getResearchReport, getResearchRun, getSourceReadOptions, listModelProfiles, listResearchRuns, researchReportUrl, submitResearch } from "./api";
import ModelProfileDialog from "./ModelProfileDialog";
import ResearchProgressPanel from "./ResearchProgressPanel";
import TaskHistory from "./TaskHistory";
import useHistoryWidth from "./useHistoryWidth";
import type { ModelProfile, ResearchAttachment, ResearchEvent, ResearchRun, RunStatus, SourceReadOptions, SourceReadSettings } from "./types";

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

const attachmentTypes = [".txt", ".md", ".csv", ".json", ".pdf", ".docx", ".png", ".jpg", ".jpeg", ".webp"];
const imageTypes = [".png", ".jpg", ".jpeg", ".webp"];
const bytesInMiB = 1024 ** 2;

function fileExtension(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot < 0 ? "" : name.slice(dot).toLowerCase();
}

function fileKey(file: File): string {
  return JSON.stringify([file.name, file.size, file.lastModified]);
}

function formatFileSize(size: number): string {
  if (size < 1024) return `${size} B`;
  if (size < bytesInMiB) return `${Math.ceil(size / 1024)} KiB`;
  return `${(size / bytesInMiB).toFixed(1)} MiB`;
}

function AttachmentChips({ attachments, onRemove }: {
  attachments: (ResearchAttachment & { id: string })[];
  onRemove?: (id: string) => void;
}) {
  return attachments.length ? (
    <ul className="attachment-chips" aria-label={onRemove ? "待提交附件" : "任务附件"}>
      {attachments.map((file) => (
        <li key={file.id} className="attachment-chip">
          {file.kind === "image" ? <Image size={16} aria-hidden="true" /> : <FileText size={16} aria-hidden="true" />}
          <span className="attachment-name" title={file.name}>{file.name}</span>
          <small>{formatFileSize(file.size)}</small>
          {onRemove ? (
            <button type="button" className="attachment-remove" onClick={() => onRemove(file.id)} aria-label={`移除 ${file.name}`}>
              <X size={14} aria-hidden="true" />
            </button>
          ) : null}
        </li>
      ))}
    </ul>
  ) : null;
}

const readSettingFields: { name: keyof SourceReadSettings; label: string }[] = [
  { name: "max_sources", label: "资料份数上限" },
  { name: "timeout_seconds", label: "单次读取超时（秒）" }
];

function ReadSettingsFields() {
  const disclosure = useRef<HTMLDetailsElement>(null);
  const [options, setOptions] = useState<SourceReadOptions | null>(null);
  const [error, setError] = useState(false);
  const [revision, setRevision] = useState(0);
  const [invalid, setInvalid] = useState<Partial<Record<keyof SourceReadSettings, string>>>({});

  useEffect(() => {
    const controller = new AbortController();
    getSourceReadOptions(controller.signal).then(
      (result) => {
        if (controller.signal.aborted) return;
        setOptions(result);
        setError(false);
      },
      () => { if (!controller.signal.aborted) setError(true); }
    );
    return () => controller.abort();
  }, [revision]);

  return (
    <details className="read-settings" ref={disclosure}>
      <summary>资料读取设置</summary>
      {error ? (
        <p className="inline-error" role="status">
          无法加载设置，提交时将使用服务端默认值。{" "}
          <button type="button" className="text-button" onClick={() => setRevision((value) => value + 1)}>重新加载设置</button>
        </p>
      ) : options ? (
        <>
          <p className="progress-note" id="read-settings-help">
            搜索入口为 {options.search_backend === "github" ? "GitHub" : "Brave Search"}，模型自行决定读取哪些公开 HTTPS 资料。份数和超时设置适用于公开资料。达到份数上限后仍可使用已读资料。
          </p>
          <div className="read-settings-fields">
            {readSettingFields.map(({ name, label }) => {
              const bounds = options.limits[name];
              return (
                <div className="field" key={name}>
                  <label htmlFor={`read-${name}`}>{label}</label>
                  <input
                    id={`read-${name}`}
                    name={name}
                    type="number"
                    min={bounds.min}
                    max={bounds.max}
                    step={1}
                    defaultValue={options.defaults[name]}
                    aria-invalid={invalid[name] ? true : undefined}
                    aria-describedby={`read-settings-help read-limit-${name}`}
                    onInvalid={(event) => {
                      if (disclosure.current) disclosure.current.open = true;
                      const message = event.currentTarget.validationMessage;
                      setInvalid((previous) => ({ ...previous, [name]: message }));
                    }}
                    onChange={() => setInvalid((previous) => ({ ...previous, [name]: undefined }))}
                  />
                  <small id={`read-limit-${name}`}>{invalid[name] || `${bounds.min}–${bounds.max}，留空使用默认值 ${options.defaults[name]}`}</small>
                </div>
              );
            })}
          </div>
        </>
      ) : <p className="progress-note" role="status">正在加载读取设置…</p>}
    </details>
  );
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

function RunDetails({ run, events, error, profileName }: { run: ResearchRun; events: ResearchEvent[]; error: string | null; profileName: string }) {
  const finished = hasFinished(run.status);
  const counters = [
    { label: "模型决策", used: run.usage.steps, limit: run.budget.max_steps },
    { label: "模型请求", used: run.usage.model_calls, limit: run.budget.max_model_calls },
    { label: "工具请求", used: run.usage.tool_calls, limit: run.budget.max_tool_calls }
  ];
  return (
    <>
      <header className="research-trace-header">
        <div>
          <div className="research-trace-title">
            <h2 id="research-trace-title">研究数字员工</h2>
            <RunBadge status={run.status} />
          </div>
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
        {counters.map(({ label, used }) => (
          <div key={label}><dt>{label}</dt><dd>{used}{finished ? <span> / {used}</span> : null}</dd></div>
        ))}
      </dl>
      <div className="research-budget-note">
        <p className="progress-note">{finished ? "本次任务的实际次数" : "当前累计次数，任务结束后确定总数。"}</p>
        <details>
          <summary>预算上限</summary>
          <p className="progress-note">{counters.map(({ label, limit }) => `${label} ${limit} 次`).join("，")}。</p>
        </details>
      </div>

      {run.reason ? <p className={run.status === "failed" ? "inline-error" : "research-reason"}>{run.reason}</p> : null}
      {error ? <p className="inline-error" role="alert">{error}</p> : null}
      {run.report_available ? <ReportPreview key={`${run.id}:${run.updated_at}`} runId={run.id} /> : null}

      <ResearchProgressPanel key={run.id} runId={run.id} updatedAt={run.updated_at} />

      <details className="trace-disclosure">
        <summary>执行记录（{events.length}）</summary>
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
                  {event.tool || event.model || event.attempt != null || event.duration_ms != null || event.error_code || event.usage?.total_tokens != null ? (
                    <div className="trace-event-details">
                      {event.tool ? <code>{event.tool}</code> : null}
                      {event.model ? <code>{event.model}</code> : null}
                      {event.attempt != null ? <span>尝试 {event.attempt}</span> : null}
                      {event.duration_ms != null ? <span>{Math.round(event.duration_ms)} ms</span> : null}
                      {event.usage?.total_tokens != null ? <span>{event.usage.total_tokens} tok</span> : null}
                      {event.error_code ? <code>{event.error_code}</code> : null}
                    </div>
                  ) : null}
                </div>
              </li>
            ))}
          </ol>
        ) : <p className="trace-waiting" role="status">等待执行记录…</p>}
      </details>
    </>
  );
}

const pollInterval = 2500;

function chronologicalValue(time: ResearchRun["created_at"]): number {
  return typeof time === "number" ? time * 1000 : Date.parse(time);
}

function orderTaskHistory(runs: ResearchRun[]): ResearchRun[] {
  return [...runs].sort((a, b) =>
    Number(Boolean(b.pinned)) - Number(Boolean(a.pinned))
    || chronologicalValue(b.created_at) - chronologicalValue(a.created_at)
    || b.id.localeCompare(a.id)
  );
}

export default function ResearchWorkspace() {
  const { workspaceRef, splitter, dragging, widthStyle } = useHistoryWidth();
  const addModelButton = useRef<HTMLButtonElement>(null);
  const newResearchButton = useRef<HTMLButtonElement>(null);
  const historyRevision = useRef(0);
  const attachmentInput = useRef<HTMLInputElement>(null);
  const attachmentButton = useRef<HTMLButtonElement>(null);
  const goalInput = useRef<HTMLTextAreaElement>(null);
  const [profiles, setProfiles] = useState<ModelProfile[] | null>(null);
  const [profileError, setProfileError] = useState<string | null>(null);
  const [profileRevision, refreshProfiles] = useState(0);
  const [profileId, setProfileId] = useState("stepfun");
  const [showModelDialog, setShowModelDialog] = useState(false);
  const [task, setTask] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [attachmentError, setAttachmentError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [runs, setRuns] = useState<ResearchRun[] | null>(null);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null | undefined>(undefined);
  const [run, setRun] = useState<ResearchRun | null>(null);
  const [events, setEvents] = useState<ResearchEvent[]>([]);
  const [traceError, setTraceError] = useState<string | null>(null);
  const [traceReload, setTraceReload] = useState(0);
  const listedRun = runs?.find((item) => item.id === runId);

  useEffect(() => {
    if (
      listedRun &&
      run &&
      listedRun.id === run.id &&
      hasFinished(run.status) &&
      listedRun.updated_at > run.updated_at
    ) {
      setTraceReload((current) => current + 1);
    }
  }, [listedRun, run]);

  useEffect(() => {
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
  }, [profileRevision]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    async function loadRuns() {
      const revision = historyRevision.current;
      try {
        const items = await listResearchRuns(controller.signal);
        if (controller.signal.aborted) return;
        if (revision === historyRevision.current) {
          setRuns(items);
          setRunsError(null);
          setRunId((selected) => selected === undefined ? items[0]?.id ?? null : selected);
        }
      } catch (cause) {
        if (!controller.signal.aborted && revision === historyRevision.current) {
          setRunsError(errorMessage(cause, "无法获取任务列表。"));
        }
      }
      if (!controller.signal.aborted) timer = window.setTimeout(loadRuns, pollInterval);
    }
    void loadRuns();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, []);

  useEffect(() => {
    if (!runId) return;
    const id = runId;
    const controller = new AbortController();
    let timer: number;
    let after = 0;
    const pageLimit = 200;
    setRun(null);
    setEvents([]);
    setTraceError(null);
    async function loadTrace() {
      try {
        const nextRun = await getResearchRun(id, controller.signal);
        if (controller.signal.aborted) return;
        setRun(nextRun);
        const fetched: ResearchEvent[] = [];
        let cursor = after;
        while (true) {
          const batch = await getResearchEvents(id, cursor, controller.signal, pageLimit);
          if (controller.signal.aborted) return;
          if (!batch.length) break;
          fetched.push(...batch);
          cursor = batch[batch.length - 1].seq;
          if (batch.length < pageLimit) break;
        }
        if (controller.signal.aborted) return;
        after = cursor;
        setTraceError(null);
        if (fetched.length) {
          setEvents((previous) => [...previous, ...fetched]);
        }
        if (hasFinished(nextRun.status)) return;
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
  }, [runId, traceReload]);

  const selectedProfile = profiles?.find((profile) => profile.id === profileId);
  const visibleRun = run?.id === runId ? run : null;
  const profileName = profiles?.find((profile) => profile.id === visibleRun?.profile_id)?.name ?? visibleRun?.profile_id;

  function updateHistoryRow(updated: ResearchRun) {
    historyRevision.current += 1;
    setRuns((previous) => previous && orderTaskHistory(previous.map((item) =>
      item.id === updated.id ? { ...item, title: updated.title, pinned: updated.pinned } : item
    )));
  }

  function removeHistoryRow(id: string) {
    historyRevision.current += 1;
    setRuns((previous) => previous && previous.filter((item) => item.id !== id));
    setRunId((selected) => selected === id ? null : selected);
  }

  function addFiles(selected: FileList | null) {
    if (!selected?.length) return;
    const next = [...files];
    let total = files.reduce((size, file) => size + file.size, 0);
    let rejected: string | null = null;
    for (const file of selected) {
      if (next.some((item) => fileKey(item) === fileKey(file))) continue;
      if (next.length >= 4) {
        rejected ??= "每项任务最多添加 4 个附件。";
        break;
      }
      if (!attachmentTypes.includes(fileExtension(file.name))) {
        rejected ??= `暂不支持“${file.name}”的文件格式。`;
        continue;
      }
      if (!file.size || file.size > 8 * bytesInMiB) {
        rejected ??= `“${file.name}”需包含内容，且大小不超过 8 MiB。`;
        continue;
      }
      if (total + file.size > 20 * bytesInMiB) {
        rejected ??= "附件总大小不能超过 20 MiB。";
        continue;
      }
      next.push(file);
      total += file.size;
    }
    setFiles(next);
    setAttachmentError(rejected);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedProfile?.configured || submitting) return;
    const brief = task.trim();
    if (brief.length < 5) {
      setSubmitError("请至少输入 5 个字符描述研究任务。");
      return;
    }
    const form = new FormData(event.currentTarget);
    const readSettings: Partial<SourceReadSettings> = {};
    for (const { name } of readSettingFields) {
      const value = form.get(name);
      if (typeof value === "string" && value.trim()) readSettings[name] = Number(value);
    }
    setSubmitting(true);
    setSubmitError(null);
    try {
      const created = await submitResearch(
        brief, selectedProfile.id, Object.keys(readSettings).length ? readSettings : undefined, files
      );
      historyRevision.current += 1;
      setRuns((previous) => orderTaskHistory([created, ...(previous ?? []).filter((item) => item.id !== created.id)]));
      setRunId(created.id);
      setTask("");
      setFiles([]);
      setAttachmentError(null);
    } catch (cause) {
      setSubmitError(errorMessage(cause, "提交任务失败，请重试。"));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="workspace research-workspace" ref={workspaceRef} style={widthStyle} data-resizing={dragging || undefined}>
      <h1 className="visually-hidden" id="workbench-title">研究工作台</h1>
      <aside id="research-history" className="research-runs" aria-labelledby="research-runs-title">
        <header className="research-panel-header">
          <h2 id="research-runs-title">任务历史</h2>
          <button type="button" className="secondary-button new-research-button" ref={newResearchButton} disabled={submitting} onClick={() => {
            setRunId(null);
            setSubmitError(null);
            goalInput.current?.focus();
          }}>
            <Plus size={16} aria-hidden="true" /> 新建研究
          </button>
        </header>
        {runsError ? <p className="inline-error" role="alert">{runsError}</p> : null}
        {!runs && !runsError ? <p className="research-list-placeholder" role="status">正在加载任务…</p> : null}
        {runs ? <TaskHistory runs={runs} selectedId={runId} fallbackFocus={newResearchButton}
          onSelect={setRunId} onUpdated={updateHistoryRow} onDeleted={removeHistoryRow}
          formatTime={formatTime} renderStatus={(status) => <RunBadge status={status} />} /> : null}
      </aside>

      {splitter}
      <section className={!runId ? "conversation conversation-draft" : "conversation"} aria-labelledby="workbench-title">
        {runId ? (
          <div className="conversation-thread" role="region" aria-label="研究对话" tabIndex={0}>
            <div className="conversation-width">
              {visibleRun ? (
                <>
                  <article className="research-user-message" aria-label="用户研究目标">
                    <p>{visibleRun.task}</p>
                    <AttachmentChips attachments={(visibleRun.attachments ?? []).map((file, index) => ({ ...file, id: String(index) }))} />
                  </article>
                  <section className="panel research-trace" aria-labelledby="research-trace-title">
                    <RunDetails run={visibleRun} events={events} error={traceError} profileName={profileName ?? visibleRun.profile_id} />
                  </section>
                </>
              ) : <p className="conversation-loading" role="status">{traceError ?? "正在读取执行记录…"}</p>}
            </div>
          </div>
        ) : <h2 className="conversation-heading">开始一项研究</h2>}

        <div className="conversation-composer">
          <form className="research-form conversation-width" onSubmit={handleSubmit} aria-busy={submitting}>
            <div className="composer-card">
              <label className="visually-hidden" htmlFor="research-goal">研究目标</label>
              <textarea
                id="research-goal"
                ref={goalInput}
                rows={3}
                minLength={5}
                maxLength={8000}
                required
                readOnly={submitting}
                value={task}
                placeholder="描述要研究的问题、比较维度和期望产物"
                onChange={(event) => {
                  setTask(event.target.value);
                  setSubmitError(null);
                }}
              />
              <AttachmentChips
                attachments={files.map((file) => ({
                  id: fileKey(file), name: file.name, size: file.size,
                  kind: imageTypes.includes(fileExtension(file.name)) ? "image" : "document"
                }))}
                onRemove={submitting ? undefined : (id) => {
                  setFiles((current) => current.filter((file) => fileKey(file) !== id));
                  setAttachmentError(null);
                  attachmentButton.current?.focus();
                }}
              />
              {attachmentError ? <p id="attachment-error" className="inline-error" role="alert">{attachmentError}</p> : null}
              <div className="composer-toolbar">
                <button type="button" className="icon-button" ref={attachmentButton} aria-label="添加附件" aria-describedby={attachmentError ? "attachment-error" : undefined} title="添加文档或图片" disabled={submitting} onClick={() => attachmentInput.current?.click()}>
                  <Plus size={19} aria-hidden="true" />
                </button>
                <input type="file" hidden multiple aria-label="附件" ref={attachmentInput} accept={attachmentTypes.join(",")} onChange={(event) => {
                  addFiles(event.currentTarget.files);
                  event.currentTarget.value = "";
                }} />
                <div className="composer-model">
                  <label className="visually-hidden" htmlFor="research-model">研究模型</label>
                  <select id="research-model" value={profileId} onChange={(event) => {
                    setProfileId(event.target.value);
                    setSubmitError(null);
                  }} aria-describedby="research-model-help" disabled={submitting}>
                    {!profiles?.length ? <option value="stepfun">StepFun</option> : null}
                    {profiles?.map((profile) => (
                      <option key={profile.id} value={profile.id}>
                        {profile.name} · {profile.model}{profile.configured ? "" : "（待配置）"}
                      </option>
                    ))}
                  </select>
                </div>
                <button type="button" className="icon-button" ref={addModelButton} aria-label="模型设置" title="模型设置" onClick={() => setShowModelDialog(true)}>
                  <Settings2 size={17} aria-hidden="true" />
                </button>
                <button type="submit" className="primary-button start-research-button" disabled={submitting || !selectedProfile?.configured} aria-describedby="research-model-help">
                  {submitting ? <Loader2 className="spin" size={17} aria-hidden="true" /> : <ArrowUp size={17} aria-hidden="true" />}
                  {submitting ? (files.length ? "正在读取附件…" : "正在提交…") : "开始研究"}
                </button>
              </div>
            </div>
            <div id="research-model-help" className="research-form-hint">
              {profileError ? (
                <><span role="alert">{profileError}</span> <button type="button" className="text-button" onClick={() => refreshProfiles((current) => current + 1)}>重新加载</button></>
              ) : !profiles ? "正在加载模型…"
                : !selectedProfile?.configured ? "请在模型设置中添加可用的研究模型 API Key。"
                : ""}
            </div>
            {submitError ? <p className="inline-error" role="alert">{submitError}</p> : null}
            <div className="composer-options">
              <ReadSettingsFields />
              <button type="button" className="text-button example-button" disabled={submitting} onClick={() => {
                setTask(sampleTask);
                setSubmitError(null);
                goalInput.current?.focus();
              }}>
                填入示例任务 <ArrowUpRight size={14} aria-hidden="true" />
              </button>
            </div>
          </form>
        </div>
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
