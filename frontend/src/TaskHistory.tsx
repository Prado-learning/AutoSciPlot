import { Ellipsis, Pencil, Pin, PinOff, Trash2, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode, RefObject } from "react";

import { deleteResearchHistory, updateResearchHistory } from "./api";
import type { ResearchRun } from "./types";
import "./history.css";

const titleLimit = 120;

function taskTitle(run: ResearchRun): string {
  return run.title ?? run.task;
}

interface HistoryActions {
  onUpdated: (run: ResearchRun) => void;
  onDeleted: (id: string) => void;
}

type DialogMode = "actions" | "rename" | "delete";

function HistoryDialog({ run, onClose, onUpdated, onDeleted }: HistoryActions & {
  run: ResearchRun;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const pinButton = useRef<HTMLButtonElement>(null);
  const titleField = useRef<HTMLInputElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const [mode, setMode] = useState<DialogMode>("actions");
  const [title, setTitle] = useState(() => taskTitle(run).slice(0, titleLimit));
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, []);

  useEffect(() => {
    if (mode === "rename") {
      titleField.current?.focus();
      titleField.current?.select();
    } else if (mode === "delete") {
      cancelButton.current?.focus();
    } else {
      pinButton.current?.focus();
    }
  }, [mode]);

  function choose(next: DialogMode) {
    setError(null);
    setMode(next);
  }

  async function apply(action: () => Promise<void>) {
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      await action();
      dialog.current?.close();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "无法更新任务历史，请重试。");
    } finally {
      setPending(false);
    }
  }

  function saveTitle(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const next = title.trim();
    if (!next) {
      setError("请输入任务名称。");
      titleField.current?.focus();
      return;
    }
    void apply(async () => onUpdated(await updateResearchHistory(run.id, { title: next })));
  }

  const dialogTitle = mode === "rename" ? "重命名任务" : mode === "delete" ? "删除任务" : "任务操作";
  const alert = error ? <p className="inline-error" id="history-dialog-error" role="alert">{error}</p> : null;

  return (
    <dialog className="history-dialog" ref={dialog} aria-labelledby="history-dialog-title" onClose={onClose}>
      <header className="history-dialog-header">
        <h2 id="history-dialog-title">{dialogTitle}</h2>
        <button className="icon-button" type="button" onClick={() => dialog.current?.close()} aria-label="关闭任务操作">
          <X size={17} aria-hidden="true" />
        </button>
      </header>
      <div className="history-dialog-body" aria-busy={pending}>
        {mode !== "rename" ? <p className="history-dialog-task">{taskTitle(run)}</p> : null}
        {mode === "actions" ? (
          <div className="history-dialog-actions">
            <button type="button" className="secondary-button" ref={pinButton} disabled={pending} onClick={() => {
              void apply(async () => onUpdated(await updateResearchHistory(run.id, { pinned: !run.pinned })));
            }}>
              {run.pinned ? <PinOff size={16} aria-hidden="true" /> : <Pin size={16} aria-hidden="true" />}
              {run.pinned ? "取消置顶" : "置顶"}
            </button>
            <button type="button" className="secondary-button" disabled={pending} onClick={() => choose("rename")}>
              <Pencil size={16} aria-hidden="true" /> 重命名
            </button>
            <button type="button" className="secondary-button history-danger-outline" disabled={pending} onClick={() => choose("delete")}>
              <Trash2 size={16} aria-hidden="true" /> 删除
            </button>
            {alert}
          </div>
        ) : mode === "rename" ? (
          <form className="history-dialog-form" onSubmit={saveTitle}>
            <label className="field">
              <span>任务名称</span>
              <input ref={titleField} value={title} maxLength={titleLimit} required readOnly={pending}
                aria-invalid={error ? true : undefined} aria-describedby={error ? "history-dialog-error" : undefined}
                onChange={(event) => { setTitle(event.target.value); setError(null); }} />
            </label>
            {alert}
            <footer className="history-dialog-footer">
              <button type="button" className="secondary-button" disabled={pending} onClick={() => dialog.current?.close()}>取消</button>
              <button type="submit" className="primary-button" disabled={pending}>{pending ? "正在保存…" : "保存名称"}</button>
            </footer>
          </form>
        ) : (
          <>
            <p className="history-dialog-note">删除后，这项任务会从历史列表中移除。后台仍保留任务记录和报告，执行中的任务会继续运行。</p>
            {alert}
            <footer className="history-dialog-footer">
              <button type="button" className="secondary-button" ref={cancelButton} disabled={pending} onClick={() => dialog.current?.close()}>取消</button>
              <button type="button" className="primary-button history-danger-button" disabled={pending} onClick={() => {
                void apply(async () => { await deleteResearchHistory(run.id); onDeleted(run.id); });
              }}>{pending ? "正在删除…" : "从历史中删除"}</button>
            </footer>
          </>
        )}
      </div>
    </dialog>
  );
}

interface TaskHistoryProps extends HistoryActions {
  runs: ResearchRun[];
  selectedId: ResearchRun["id"] | null | undefined;
  fallbackFocus: RefObject<HTMLButtonElement>;
  onSelect: (id: string) => void;
  renderStatus: (status: ResearchRun["status"]) => ReactNode;
  formatTime: (time: ResearchRun["created_at"]) => string;
}

export default function TaskHistory({ runs, selectedId, fallbackFocus, onSelect, renderStatus, formatTime, onUpdated, onDeleted }: TaskHistoryProps) {
  const [target, setTarget] = useState<ResearchRun | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);

  function closeActions() {
    setTarget(null);
    window.requestAnimationFrame(() => {
      const prior = trigger.current;
      (prior?.isConnected ? prior : fallbackFocus.current)?.focus();
    });
  }

  return (
    <>
      {runs.length ? (
        <ul className="research-run-list">
          {runs.map((run) => (
            <li key={run.id} className="history-row">
              <button className="history-select-button" type="button" aria-pressed={selectedId === run.id} onClick={() => onSelect(run.id)}>
                <span className="research-run-name" title={taskTitle(run)}>{taskTitle(run)}</span>
                <span className="research-run-meta">
                  <span>{formatTime(run.created_at)}</span>
                  <span className="history-row-status">
                    {run.pinned ? <span className="history-pin" title="已置顶"><Pin size={13} aria-hidden="true" /><span className="visually-hidden">已置顶</span></span> : null}
                    {renderStatus(run.status)}
                  </span>
                </span>
              </button>
              <button className="history-action-button" type="button" title="任务操作" aria-haspopup="dialog" aria-label={`任务操作：${taskTitle(run)}`} onClick={(event) => {
                trigger.current = event.currentTarget;
                setTarget(run);
              }}>
                <Ellipsis size={17} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      ) : <p className="research-list-placeholder">暂无任务</p>}
      {target ? <HistoryDialog run={target} onClose={closeActions} onUpdated={onUpdated} onDeleted={onDeleted} /> : null}
    </>
  );
}
