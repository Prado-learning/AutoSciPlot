from app.agents.state import AgentContext
from app.core.config import settings
from app.models.schemas import FigureRequest, FigureResponse, OutputFormat, ProviderName
from app.providers.base import ModelMessage, ProviderError
from app.providers.router import ProviderRouter
from app.tools.figure_renderer import FigureRenderer


SYSTEM_PROMPT = """You are AutoSciPlot, a scientific figure generation agent.
You design precise, publication-aware visual outputs for research papers and technical reports.
Optimize for truthful structure, clear panel hierarchy, reproducibility, accessibility, and editability.
Return compact planning notes with panel layout, visual encodings, labels, and risk checks."""


class ResearchFigureAgent:
    def __init__(
        self,
        provider_router: ProviderRouter | None = None,
        renderer: FigureRenderer | None = None,
    ) -> None:
        self.provider_router = provider_router or ProviderRouter()
        self.renderer = renderer or FigureRenderer()

    async def run(self, request: FigureRequest) -> FigureResponse:
        provider_name = request.provider or ProviderName(settings.default_model_provider)
        provider = self.provider_router.get(provider_name)
        model = request.model or provider.default_model
        context = AgentContext(request=request, provider=provider_name, model=model)

        await self._plan(context, provider)
        self._render(context)
        await self._review(context, provider)

        return FigureResponse(
            provider=context.provider,
            model=context.model,
            summary=self._summarize(context),
            steps=context.steps,
            artifacts=context.artifacts,
            warnings=context.warnings,
        )

    async def _plan(self, context: AgentContext, provider) -> None:
        request = context.request
        prompt = (
            f"Figure brief:\n{request.prompt}\n\n"
            f"Intent: {request.intent.value}\n"
            f"Audience: {request.audience}\n"
            f"Style: {request.style}\n"
            f"Output format: {request.output_format.value}\n"
            f"Constraints: {', '.join(request.constraints) or 'none'}\n"
            f"Data context:\n{request.data_context or 'none'}"
        )
        try:
            completion = await provider.complete(
                [
                    ModelMessage(role="system", content=SYSTEM_PROMPT),
                    ModelMessage(role="user", content=prompt),
                ],
                model=context.model,
            )
            context.plan = completion.text
            context.add_step(
                "planner",
                "succeeded",
                "Created figure plan and layout requirements.",
                provider=context.provider.value,
                model=completion.model,
            )
        except ProviderError as exc:
            context.plan = self.renderer.fallback_plan(request)
            context.warnings.append(str(exc))
            context.add_step(
                "planner",
                "degraded",
                "Provider failed; used deterministic fallback plan.",
                provider=context.provider.value,
            )

    def _render(self, context: AgentContext) -> None:
        if context.request.output_format is not OutputFormat.SVG:
            context.warnings.append(
                "Current scaffold renders SVG directly; PNG/PDF/PPTX exporters are extension points."
            )

        artifact = self.renderer.render_svg(context.request, context.plan or "")
        context.artifacts.append(artifact)
        context.add_step(
            "renderer",
            "succeeded",
            "Rendered editable SVG artifact from the agent plan.",
            artifact=str(artifact.id),
        )

    async def _review(self, context: AgentContext, provider) -> None:
        review_prompt = (
            "Review this scientific figure plan for clarity, missing labels, accessibility, "
            "and likely reviewer objections. Keep the answer under 120 words.\n\n"
            f"Plan:\n{context.plan}\n\n"
            f"Brief:\n{context.request.prompt}"
        )
        try:
            completion = await provider.complete(
                [
                    ModelMessage(role="system", content=SYSTEM_PROMPT),
                    ModelMessage(role="user", content=review_prompt),
                ],
                model=context.model,
            )
            context.critique = completion.text
            context.add_step("critic", "succeeded", "Completed quality review.", model=completion.model)
        except ProviderError as exc:
            context.warnings.append(f"Critic skipped: {exc}")
            context.add_step("critic", "skipped", "Provider unavailable for quality review.")

    def _summarize(self, context: AgentContext) -> str:
        if context.critique:
            return context.critique
        return "Generated an editable SVG scientific figure draft with a structured agent workflow."
