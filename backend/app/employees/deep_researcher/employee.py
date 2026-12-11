import hashlib
import re
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import Field

from app.infra.tools.registry import Tool, ToolError, ToolRegistry
from app.infra.tools.web import read_source, source_excerpts, web_search
from app.models.research import (
    Budget,
    FindingArgs,
    FindingsArgs,
    ReadArgs,
    RevisePlan,
    SearchArgs,
    SourceSearchArgs,
    StrictModel,
)


class EmployeeSpec(StrictModel):
    id: str
    version: str
    tools: list[str]
    max_concurrent_runs: int = Field(ge=1, le=16)
    budget: Budget
    prompt: str = Field(min_length=1, max_length=12000)


@lru_cache
def employee_spec() -> EmployeeSpec:
    path = Path(__file__).with_name("employee.yaml")
    return EmployeeSpec.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def checkpoint() -> dict:
    return {
        "plan": None,
        "sources": {},
        "findings": {},
        "searches": {},
        "urls": {},
        "blocked_hosts": [],
        "observations": [],
        "stalled": 0,
    }


def update_plan(state: dict, plan: RevisePlan) -> dict:
    previous = state["plan"]
    payload = plan.model_dump(exclude={"kind"})
    for key in ("subjects", "dimensions"):
        if len(set(payload[key])) != len(payload[key]):
            raise ToolError("计划对象和维度应分别去重。")
    if previous and not set(previous["dimensions"]).issubset(plan.dimensions):
        raise ToolError("计划修订必须保留现有比较维度。")
    if previous and all(
        previous[key] == payload[key] for key in ("subjects", "dimensions", "questions")
    ):
        return previous
    payload["version"] = (previous["version"] if previous else 0) + 1
    state["plan"] = payload
    return payload


async def save_finding(args: FindingArgs, state: dict) -> dict:
    plan = state["plan"]
    if args.subject not in plan["subjects"] or args.dimension not in plan["dimensions"]:
        raise ToolError("发现必须使用当前计划中已有的对象及维度。")
    for citation in args.citations:
        source = state["sources"].get(citation.source_id)
        if source is None or not any(
            excerpt["id"] == citation.excerpt_id for excerpt in source["excerpts"]
        ):
            raise ToolError("引用必须指向本次运行中已读取的来源和真实摘录。")
    digest = hashlib.sha256(args.model_dump_json().encode()).hexdigest()
    return {"id": f"f-{digest[:16]}", **args.model_dump()}


async def save_findings(args: FindingsArgs, state: dict) -> dict:
    findings, errors = [], []
    for item in args.items:
        try:
            findings.append(await save_finding(item, state))
        except ToolError as exc:
            errors.append({"subject": item.subject, "dimension": item.dimension, "error": str(exc)})
    return {"findings": findings, "errors": errors}


async def search_source(args: SourceSearchArgs, state: dict) -> dict:
    source = state["sources"].get(args.source_id)
    if source is None:
        raise ToolError("请使用本任务已经读取的 source_id。")
    query = args.query.casefold()
    terms = {term for term in re.findall(r"[\w]+", query) if len(term) > 1}
    scored = []
    minimum_length = 1 if source.get("attachment_kind") else 20
    for excerpt in source_excerpts(source["text"], minimum_length=minimum_length):
        passage = excerpt["text"].casefold()
        score = sum(term in passage for term in terms) + 2 * (query in passage)
        if score:
            scored.append((score, excerpt))
    scored.sort(key=lambda item: item[0], reverse=True)
    return {"source_id": args.source_id, "matches": [excerpt for _, excerpt in scored[:6]]}


def tool_registry(search=web_search, read=read_source) -> ToolRegistry:
    return ToolRegistry(
        {
            "web_search": Tool(SearchArgs, search),
            "read_source": Tool(ReadArgs, read),
            "search_source": Tool(SourceSearchArgs, search_source, external=False),
            "save_finding": Tool(FindingArgs, save_finding, external=False),
            "save_findings": Tool(FindingsArgs, save_findings, external=False),
        }
    )
