from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, Field


class FigureIntent(str, Enum):
    RESEARCH_FIGURE = "research_figure"
    REPORT_SLIDE = "report_slide"
    SCHEMATIC = "schematic"
    METHOD_WORKFLOW = "method_workflow"
    DATA_STORY = "data_story"


class OutputFormat(str, Enum):
    SVG = "svg"
    PNG = "png"
    PDF = "pdf"
    PPTX = "pptx"


class ProviderName(str, Enum):
    MOCK = "mock"
    OPENAI = "openai"
    CLAUDE = "claude"
    GEMINI = "gemini"
    DEEPSEEK = "deepseek"


class FigureRequest(BaseModel):
    prompt: str = Field(..., min_length=8, max_length=6000)
    intent: FigureIntent = FigureIntent.RESEARCH_FIGURE
    output_format: OutputFormat = OutputFormat.SVG
    provider: ProviderName | None = None
    model: str | None = None
    audience: str = Field(default="scientific peers", max_length=200)
    style: str = Field(default="clean journal style", max_length=200)
    constraints: list[str] = Field(default_factory=list, max_length=20)
    data_context: str | None = Field(default=None, max_length=12000)


class AgentStep(BaseModel):
    name: str
    status: str
    summary: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class FigureArtifact(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    filename: str
    mime_type: str
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class FigureResponse(BaseModel):
    request_id: UUID = Field(default_factory=uuid4)
    provider: ProviderName
    model: str
    summary: str
    steps: list[AgentStep]
    artifacts: list[FigureArtifact]
    warnings: list[str] = Field(default_factory=list)


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobRecord(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    status: JobStatus
    request: FigureRequest
    response: FigureResponse | None = None
    error: str | None = None
