from html import escape
from textwrap import shorten

from app.models.schemas import FigureArtifact, FigureIntent, FigureRequest


class FigureRenderer:
    def fallback_plan(self, request: FigureRequest) -> str:
        return (
            f"Create a {request.intent.value} with a clear title, 2-3 panels, labeled axes, "
            "legend, callouts, and a reproducible visual hierarchy."
        )

    def render_svg(self, request: FigureRequest, plan: str) -> FigureArtifact:
        title = self._title_from_prompt(request.prompt)
        subtitle = shorten(request.audience, width=90, placeholder="...")
        panel_b = self._panel_b_label(request.intent)
        plan_excerpt = shorten(plan.replace("\n", " "), width=180, placeholder="...")

        svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720" role="img" aria-label="{escape(title)}">
  <rect width="1280" height="720" fill="#f8fafc"/>
  <rect x="40" y="34" width="1200" height="652" rx="18" fill="#ffffff" stroke="#cbd5e1"/>
  <text x="76" y="86" font-family="Inter, Arial, sans-serif" font-size="34" font-weight="700" fill="#0f172a">{escape(title)}</text>
  <text x="78" y="120" font-family="Inter, Arial, sans-serif" font-size="16" fill="#475569">{escape(subtitle)}</text>

  <g transform="translate(78 158)">
    <rect width="518" height="386" rx="12" fill="#f8fafc" stroke="#cbd5e1"/>
    <text x="24" y="42" font-family="Inter, Arial, sans-serif" font-size="20" font-weight="700" fill="#0f172a">A. Primary result</text>
    <line x1="68" y1="320" x2="460" y2="320" stroke="#334155" stroke-width="2"/>
    <line x1="68" y1="320" x2="68" y2="78" stroke="#334155" stroke-width="2"/>
    <path d="M68 286 C140 238, 200 250, 260 192 S386 132, 460 98" fill="none" stroke="#0f766e" stroke-width="5"/>
    <path d="M68 302 C148 292, 220 268, 298 224 S405 186, 460 152" fill="none" stroke="#b45309" stroke-width="5" stroke-dasharray="12 10"/>
    <circle cx="260" cy="192" r="8" fill="#0f766e"/>
    <circle cx="298" cy="224" r="8" fill="#b45309"/>
    <text x="180" y="356" font-family="Inter, Arial, sans-serif" font-size="15" fill="#475569">Condition / time</text>
    <text x="-242" y="34" transform="rotate(-90)" font-family="Inter, Arial, sans-serif" font-size="15" fill="#475569">Response</text>
    <rect x="330" y="272" width="142" height="54" rx="8" fill="#ffffff" stroke="#cbd5e1"/>
    <line x1="348" y1="291" x2="382" y2="291" stroke="#0f766e" stroke-width="4"/>
    <text x="392" y="296" font-family="Inter, Arial, sans-serif" font-size="13" fill="#334155">Model</text>
    <line x1="348" y1="310" x2="382" y2="310" stroke="#b45309" stroke-width="4" stroke-dasharray="8 6"/>
    <text x="392" y="315" font-family="Inter, Arial, sans-serif" font-size="13" fill="#334155">Baseline</text>
  </g>

  <g transform="translate(630 158)">
    <rect width="572" height="178" rx="12" fill="#f8fafc" stroke="#cbd5e1"/>
    <text x="24" y="42" font-family="Inter, Arial, sans-serif" font-size="20" font-weight="700" fill="#0f172a">B. {escape(panel_b)}</text>
    <g transform="translate(30 78)">
      <rect width="120" height="54" rx="10" fill="#dbeafe" stroke="#60a5fa"/>
      <text x="60" y="34" text-anchor="middle" font-family="Inter, Arial, sans-serif" font-size="14" fill="#1e3a8a">Input</text>
      <path d="M136 27 H188" stroke="#64748b" stroke-width="2" marker-end="url(#arrow)"/>
      <rect x="198" width="120" height="54" rx="10" fill="#ccfbf1" stroke="#2dd4bf"/>
      <text x="258" y="34" text-anchor="middle" font-family="Inter, Arial, sans-serif" font-size="14" fill="#134e4a">Agent</text>
      <path d="M334 27 H386" stroke="#64748b" stroke-width="2" marker-end="url(#arrow)"/>
      <rect x="396" width="120" height="54" rx="10" fill="#fef3c7" stroke="#f59e0b"/>
      <text x="456" y="34" text-anchor="middle" font-family="Inter, Arial, sans-serif" font-size="14" fill="#78350f">Figure</text>
    </g>
  </g>

  <g transform="translate(630 366)">
    <rect width="572" height="178" rx="12" fill="#f8fafc" stroke="#cbd5e1"/>
    <text x="24" y="42" font-family="Inter, Arial, sans-serif" font-size="20" font-weight="700" fill="#0f172a">C. Design rationale</text>
    <foreignObject x="24" y="64" width="520" height="92">
      <div xmlns="http://www.w3.org/1999/xhtml" style="font-family: Inter, Arial, sans-serif; color:#334155; font-size:15px; line-height:1.45;">
        {escape(plan_excerpt)}
      </div>
    </foreignObject>
  </g>

  <g transform="translate(78 574)">
    <rect width="1124" height="72" rx="12" fill="#0f172a"/>
    <text x="24" y="31" font-family="Inter, Arial, sans-serif" font-size="16" font-weight="700" fill="#f8fafc">Export notes</text>
    <text x="24" y="55" font-family="Inter, Arial, sans-serif" font-size="14" fill="#cbd5e1">Editable SVG scaffold. Replace placeholder curves, labels, and callouts with validated data before submission.</text>
  </g>

  <defs>
    <marker id="arrow" markerWidth="10" markerHeight="10" refX="7" refY="3" orient="auto" markerUnits="strokeWidth">
      <path d="M0,0 L0,6 L8,3 z" fill="#64748b"/>
    </marker>
  </defs>
</svg>"""
        return FigureArtifact(
            filename="autosciplot_figure.svg",
            mime_type="image/svg+xml",
            content=svg,
            metadata={"renderer": "svg_scaffold", "intent": request.intent.value},
        )

    def _title_from_prompt(self, prompt: str) -> str:
        clean = " ".join(prompt.strip().split())
        return shorten(clean, width=82, placeholder="...")

    def _panel_b_label(self, intent: FigureIntent) -> str:
        labels = {
            FigureIntent.RESEARCH_FIGURE: "Experimental design",
            FigureIntent.REPORT_SLIDE: "Narrative flow",
            FigureIntent.SCHEMATIC: "System architecture",
            FigureIntent.METHOD_WORKFLOW: "Method workflow",
            FigureIntent.DATA_STORY: "Evidence chain",
        }
        return labels[intent]
