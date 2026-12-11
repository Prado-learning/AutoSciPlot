import { useEffect, useState } from "react";

import { getResearchProgress } from "./api";
import type { ResearchProgress } from "./types";

function SourceLink({ title, url }: { title: string; url: string }) {
  try {
    const target = new URL(url);
    if (target.protocol === "https:" && !target.username && !target.password) {
      return <a href={target.href} target="_blank" rel="noreferrer">{title}</a>;
    }
  } catch {
    // A historical source can have no external link.
  }
  return <span>{title}</span>;
}

export default function ResearchProgressPanel({ runId, updatedAt }: { runId: string; updatedAt: number | string }) {
  const [progress, setProgress] = useState<ResearchProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    getResearchProgress(runId, controller.signal).then(
      (result) => {
        if (controller.signal.aborted) return;
        setProgress(result);
        setError(null);
      },
      () => {
        if (!controller.signal.aborted) setError("无法读取最新的中间成果。");
      }
    );
    return () => controller.abort();
  }, [runId, updatedAt, revision]);

  const sourceById = new Map(progress?.sources.map((source) => [source.id, source]));

  return (
    <section className="research-progress" aria-labelledby="research-progress-title">
      <h3 id="research-progress-title">中间成果</h3>
      {error ? (
        <p role="status" className="inline-error">
          {error} <button type="button" className="text-button" onClick={() => setRevision((value) => value + 1)}>重新加载中间成果</button>
        </p>
      ) : !progress ? <p role="status">正在读取中间成果…</p> : null}
      {progress ? (
        <>
          <p className="progress-note">
            本次最多保存 {progress.read_settings.max_sources} 份公开资料，单次读取限时 {progress.read_settings.timeout_seconds} 秒。
            {progress.sources.some((source) => source.url.startsWith("attachment:")) ? " 已读资料也包含任务附件。" : null}
          </p>

          <div className="progress-plan">
            <h4>研究计划{progress.plan ? ` · 第 ${progress.plan.version} 版` : ""}</h4>
            {progress.plan ? (
              <>
                <p>{progress.plan.reason}</p>
                <dl className="progress-plan-list">
                  <div><dt>研究对象</dt><dd>{progress.plan.subjects.join("、")}</dd></div>
                  <div><dt>比较维度</dt><dd>{progress.plan.dimensions.join("、")}</dd></div>
                </dl>
                {progress.plan.questions.length > 0 ? (
                  <ul className="progress-questions">
                    {progress.plan.questions.map((question, index) => <li key={index}>{question}</li>)}
                  </ul>
                ) : null}
              </>
            ) : <p className="progress-note">模型会根据搜索与读取结果确定研究对象。</p>}
          </div>

          <details className="progress-group">
            <summary>已读资料（{progress.source_count}）</summary>
            {progress.sources.length ? (
              <ul className="progress-items">
                {progress.sources.map((source) => (
                  <li key={source.id}>
                    <SourceLink title={source.title || source.url} url={source.url} />
                    {source.excerpts.length ? (
                      <details className="progress-excerpts">
                        <summary>查看摘录</summary>
                        {source.excerpts.map((excerpt) => (
                          <blockquote key={excerpt.id}><code>{excerpt.id}</code> {excerpt.text}</blockquote>
                        ))}
                      </details>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : <p className="progress-note">暂无已读资料。</p>}
          </details>

          <details className="progress-group">
            <summary>证据笔记（{progress.finding_count}）</summary>
            {progress.finding_count > progress.findings.length ? (
              <p className="progress-note">当前显示最近 {progress.findings.length} 条笔记。</p>
            ) : null}
            {progress.findings.length ? (
              <ul className="progress-items">
                {progress.findings.map((finding) => (
                  <li key={finding.id}>
                    <strong>{finding.subject} · {finding.dimension}</strong>
                    <p>{finding.claim}</p>
                    {finding.citations.length ? (
                      <ul className="progress-citations" aria-label="证据引用">
                        {finding.citations.map((citation, index) => {
                          const source = sourceById.get(citation.source_id);
                          const title = `${source?.title || citation.source_id} · ${citation.excerpt_id}`;
                          return <li key={`${citation.source_id}:${citation.excerpt_id}:${index}`}><SourceLink title={title} url={source?.url ?? ""} /></li>;
                        })}
                      </ul>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : <p className="progress-note">暂无已保存的证据笔记。</p>}
          </details>
        </>
      ) : null}
    </section>
  );
}
