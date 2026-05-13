from dataclasses import dataclass, field

from app.models.schemas import AgentStep, FigureArtifact, FigureRequest, ProviderName


@dataclass
class AgentContext:
    request: FigureRequest
    provider: ProviderName
    model: str
    plan: str | None = None
    critique: str | None = None
    steps: list[AgentStep] = field(default_factory=list)
    artifacts: list[FigureArtifact] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add_step(self, name: str, status: str, summary: str, **metadata: object) -> None:
        self.steps.append(
            AgentStep(
                name=name,
                status=status,
                summary=summary,
                metadata=dict(metadata),
            )
        )
