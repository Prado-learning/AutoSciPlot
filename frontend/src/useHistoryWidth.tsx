import { useEffect, useRef, useState } from "react";
import type { CSSProperties, KeyboardEvent, PointerEvent } from "react";

const defaultWidth = 248;
const minimumWidth = 192;
const maximumWidth = 560;
const minimumConversationWidth = 400;
const storageKey = "autosciplot.history-width";

function clampWidth(width: number, limit = maximumWidth) {
  return Math.round(Math.min(limit, Math.max(minimumWidth, width)));
}

function loadWidth() {
  try {
    const saved = window.localStorage.getItem(storageKey);
    if (saved && Number.isFinite(Number(saved))) return clampWidth(Number(saved));
  } catch {
    // The divider remains usable when storage is unavailable.
  }
  return defaultWidth;
}

function saveWidth(width: number) {
  try {
    window.localStorage.setItem(storageKey, String(width));
  } catch {
    // The current page still retains the chosen width.
  }
}

export default function useHistoryWidth() {
  const workspaceRef = useRef<HTMLElement>(null);
  const drag = useRef<{ pointerId: number; startX: number; startWidth: number; width: number } | null>(null);
  const [preferredWidth, setPreferredWidth] = useState(loadWidth);
  const [workspaceWidth, setWorkspaceWidth] = useState(() => window.innerWidth);
  const [dragging, setDragging] = useState(false);
  const limit = clampWidth(workspaceWidth - minimumConversationWidth);
  const width = clampWidth(preferredWidth, limit);

  useEffect(() => {
    const workspace = workspaceRef.current;
    if (!workspace) return;
    const measure = () => setWorkspaceWidth(workspace.clientWidth);
    const observer = new ResizeObserver(measure);
    measure();
    observer.observe(workspace);
    return () => observer.disconnect();
  }, []);

  function adjust(event: KeyboardEvent<HTMLDivElement>) {
    const step = event.shiftKey ? 40 : 16;
    let requested: number;
    switch (event.key) {
      case "ArrowLeft": requested = width - step; break;
      case "ArrowRight": requested = width + step; break;
      case "Home": requested = minimumWidth; break;
      case "End": requested = limit; break;
      default: return;
    }
    event.preventDefault();
    const next = clampWidth(requested, limit);
    setPreferredWidth(next);
    saveWidth(next);
  }

  function finishDrag(event: PointerEvent<HTMLDivElement>) {
    if (!drag.current || drag.current.pointerId !== event.pointerId) return;
    saveWidth(drag.current.width);
    drag.current = null;
    setDragging(false);
  }

  const splitter = (
    <div
      className="history-splitter"
      role="separator"
      tabIndex={0}
      aria-labelledby="research-runs-title"
      aria-controls="research-history"
      aria-orientation="vertical"
      aria-valuemin={minimumWidth}
      aria-valuemax={limit}
      aria-valuenow={width}
      aria-valuetext={`${width} 像素`}
      title="拖动调整任务历史宽度，也可使用左右方向键"
      onKeyDown={adjust}
      onPointerDown={(event) => {
        if (event.button !== 0 || drag.current) return;
        event.preventDefault();
        event.currentTarget.focus();
        event.currentTarget.setPointerCapture(event.pointerId);
        drag.current = { pointerId: event.pointerId, startX: event.clientX, startWidth: width, width };
        setDragging(true);
      }}
      onPointerMove={(event) => {
        const current = drag.current;
        if (!current || current.pointerId !== event.pointerId) return;
        current.width = clampWidth(current.startWidth + event.clientX - current.startX, limit);
        setPreferredWidth(current.width);
      }}
      onPointerUp={finishDrag}
      onLostPointerCapture={finishDrag}
    />
  );

  return { workspaceRef, splitter, dragging, widthStyle: { "--history-width": `${width}px` } as CSSProperties };
}
