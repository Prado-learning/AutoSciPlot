import { Download, FlaskConical, Image, Loader2, Sparkles } from "lucide-react";
import { FormEvent, useMemo, useState } from "react";

import { createFigure } from "./api";
import ResearchWorkspace from "./ResearchWorkspace";
import type { FigureIntent, FigureRequest, FigureResponse, OutputFormat, ProviderName } from "./types";

const providerOptions: ProviderName[] = ["mock", "openai", "claude", "gemini", "deepseek"];
const intentOptions: FigureIntent[] = [
  "research_figure",
  "report_slide",
  "schematic",
  "method_workflow",
  "data_story"
];
const formatOptions: OutputFormat[] = ["svg", "png", "pdf", "pptx"];

const defaultPrompt =
  "Create a journal-style three-panel figure comparing baseline and agent-assisted analysis across accuracy, runtime, and interpretability.";

function App() {
  const [view, setView] = useState<"research" | "figure">("research");

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <FlaskConical size={22} aria-hidden="true" />
          <span>AutoSciPlot</span>
        </div>
        <nav className="workspace-nav" aria-label="工作区">
          <button type="button" aria-pressed={view === "research"} onClick={() => setView("research")}>
            研究任务
          </button>
          <button type="button" aria-pressed={view === "figure"} onClick={() => setView("figure")}>
            科研绘图
          </button>
        </nav>
      </header>

      <div className="workspace-view" hidden={view !== "research"}>
        <ResearchWorkspace active={view === "research"} />
      </div>
      <div className="workspace-view" hidden={view !== "figure"}>
        <FigureWorkspace />
      </div>
    </div>
  );
}

function FigureWorkspace() {
  const [prompt, setPrompt] = useState(defaultPrompt);
  const [provider, setProvider] = useState<ProviderName>("mock");
  const [intent, setIntent] = useState<FigureIntent>("research_figure");
  const [format, setFormat] = useState<OutputFormat>("svg");
  const [audience, setAudience] = useState("scientific peers");
  const [style, setStyle] = useState("clean journal style");
  const [constraints, setConstraints] = useState("editable SVG, colorblind-safe palette, labeled panels");
  const [dataContext, setDataContext] = useState("");
  const [response, setResponse] = useState<FigureResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const artifact = response?.artifacts[0];
  const constraintList = useMemo(
    () =>
      constraints
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
    [constraints]
  );

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setIsSubmitting(true);
    setError(null);

    const payload: FigureRequest = {
      prompt,
      provider,
      intent,
      output_format: format,
      audience,
      style,
      constraints: constraintList,
      data_context: dataContext || undefined
    };

    try {
      const result = await createFigure(payload);
      setResponse(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unknown request failure");
    } finally {
      setIsSubmitting(false);
    }
  }

  function downloadArtifact() {
    if (!artifact) {
      return;
    }
    const blob = new Blob([artifact.content], { type: artifact.mime_type });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = artifact.filename;
    link.click();
    URL.revokeObjectURL(url);
  }

  return (
      <main className="workspace" lang="en">
        <section className="panel controls">
          <form onSubmit={handleSubmit} className="form">
            <label className="field field-span">
              <span>Brief</span>
              <textarea value={prompt} onChange={(event) => setPrompt(event.target.value)} rows={7} />
            </label>

            <label className="field">
              <span>Provider</span>
              <select value={provider} onChange={(event) => setProvider(event.target.value as ProviderName)}>
                {providerOptions.map((option) => (
                  <option value={option} key={option}>
                    {option}
                  </option>
                ))}
              </select>
            </label>

            <label className="field">
              <span>Intent</span>
              <select value={intent} onChange={(event) => setIntent(event.target.value as FigureIntent)}>
                {intentOptions.map((option) => (
                  <option value={option} key={option}>
                    {option}
                  </option>
                ))}
              </select>
            </label>

            <label className="field">
              <span>Format</span>
              <select value={format} onChange={(event) => setFormat(event.target.value as OutputFormat)}>
                {formatOptions.map((option) => (
                  <option value={option} key={option}>
                    {option}
                  </option>
                ))}
              </select>
            </label>

            <label className="field">
              <span>Audience</span>
              <input value={audience} onChange={(event) => setAudience(event.target.value)} />
            </label>

            <label className="field field-span">
              <span>Style</span>
              <input value={style} onChange={(event) => setStyle(event.target.value)} />
            </label>

            <label className="field field-span">
              <span>Constraints</span>
              <input value={constraints} onChange={(event) => setConstraints(event.target.value)} />
            </label>

            <label className="field field-span">
              <span>Data context</span>
              <textarea value={dataContext} onChange={(event) => setDataContext(event.target.value)} rows={5} />
            </label>

            <button type="submit" className="primary-button" disabled={isSubmitting}>
              {isSubmitting ? <Loader2 className="spin" size={18} /> : <Sparkles size={18} />}
              <span>{isSubmitting ? "Generating" : "Generate"}</span>
            </button>
          </form>
        </section>

        <section className="panel preview">
          <div className="preview-header">
            <div>
              <span className="eyebrow">Artifact</span>
              <h1>{artifact?.filename ?? "Draft canvas"}</h1>
            </div>
            <button className="icon-button" type="button" aria-label="Download figure" onClick={downloadArtifact} disabled={!artifact}>
              <Download size={18} aria-hidden="true" />
            </button>
          </div>

          <div className="canvas">
            {artifact?.mime_type === "image/svg+xml" ? (
              <div className="svg-frame" dangerouslySetInnerHTML={{ __html: artifact.content }} />
            ) : (
              <div className="empty-state">
                <Image size={38} />
              </div>
            )}
          </div>

          {error ? <div className="error">{error}</div> : null}

          {response ? (
            <div className="run-log">
              <div className="summary">{response.summary}</div>
              <div className="steps">
                {response.steps.map((step) => (
                  <div className="step" key={`${step.name}-${step.status}`}>
                    <strong>{step.name}</strong>
                    <span>{step.status}</span>
                    <p>{step.summary}</p>
                  </div>
                ))}
              </div>
              {response.warnings.map((warning) => (
                <div className="warning" key={warning}>
                  {warning}
                </div>
              ))}
            </div>
          ) : null}
        </section>
      </main>
  );
}

export default App;
