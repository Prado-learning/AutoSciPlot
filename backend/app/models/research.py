from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
ProfileID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
SourceURL = Annotated[str, StringConstraints(strip_whitespace=True, min_length=9, max_length=2048)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Budget(StrictModel):
    max_steps: int = Field(default=36, ge=1, le=160)
    max_model_calls: int = Field(default=44, ge=1, le=200)
    max_tool_calls: int = Field(default=36, ge=0, le=160)
    wall_seconds: int = Field(default=2700, ge=1, le=7200)


SOURCE_READ_LIMITS = {
    "max_sources": {"min": 1, "max": 36},
    "timeout_seconds": {"min": 5, "max": 60},
}


class SourceReadSettings(StrictModel):
    max_sources: int = Field(
        default=18,
        ge=SOURCE_READ_LIMITS["max_sources"]["min"],
        le=SOURCE_READ_LIMITS["max_sources"]["max"],
        strict=True,
    )
    timeout_seconds: int = Field(
        default=25,
        ge=SOURCE_READ_LIMITS["timeout_seconds"]["min"],
        le=SOURCE_READ_LIMITS["timeout_seconds"]["max"],
        strict=True,
    )


def source_read_settings(state: dict) -> SourceReadSettings:
    if "read_settings" in state:
        return SourceReadSettings.model_validate(state["read_settings"])
    return SourceReadSettings(max_sources=36, timeout_seconds=60)


class SubmitResearch(StrictModel):
    task: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=8000)]
    profile_id: ProfileID = "stepfun"
    budget: Budget | None = None
    read_settings: SourceReadSettings | None = None


class ResearchHistoryPatch(StrictModel):
    title: Label | None = None
    pinned: bool = Field(default=False, strict=True)


class RevisePlan(StrictModel):
    kind: Literal["revise_plan"]
    subjects: list[Label] = Field(min_length=1, max_length=8)
    dimensions: list[Label] = Field(min_length=1, max_length=8)
    questions: list[Note] = Field(max_length=10)
    reason: Note
    candidate_sources: dict[Label, SourceURL] = Field(default_factory=dict, max_length=8)


class ToolCall(StrictModel):
    kind: Literal["tool_call"]
    tool: Label
    args: dict


class Conclusion(StrictModel):
    dimension: Label
    claim: Note
    finding_ids: list[Label] = Field(min_length=1, max_length=10)


class Finish(StrictModel):
    kind: Literal["finish"]
    selected_finding_ids: list[Label] = Field(max_length=40)
    conclusions: list[Conclusion] = Field(default_factory=list, max_length=8)
    open_questions: list[Note] = Field(default_factory=list, max_length=12)


ACTION = TypeAdapter(Annotated[RevisePlan | ToolCall | Finish, Field(discriminator="kind")])


class SearchArgs(StrictModel):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=350)]


class ReadArgs(StrictModel):
    url: SourceURL


class SourceSearchArgs(SearchArgs):
    source_id: Label


class Citation(StrictModel):
    source_id: Label
    excerpt_id: Label


class FindingArgs(StrictModel):
    subject: Label
    dimension: Label
    claim: Note
    citations: list[Citation] = Field(min_length=1, max_length=6)


class FindingsArgs(StrictModel):
    items: list[FindingArgs] = Field(min_length=1, max_length=8)
