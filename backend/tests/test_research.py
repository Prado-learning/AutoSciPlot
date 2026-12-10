import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.employees.deep_researcher.employee import employee_spec, tool_registry
from app.harness.action_parser import InvalidAction
from app.harness.context_manager import allowed_actions, available_tools
from app.harness.loop import Runner, ground_plan
from app.infra.artifacts.export import export_run
from app.infra.queue.worker import consume
from app.infra.state.sqlite import Store
from app.infra.tools.web import make_source
from app.main import create_app
from app.models.research import RevisePlan
from app.providers.base import ModelCompletion


def test_replanning_requires_tool_progress():
    state = {
        "plan": None,
        "observations": [],
        "findings": {},
        "employee": {"tools": ["web_search", "read_source", "save_findings"]},
    }
    assert allowed_actions(state, False) == ["tool_call"]
    assert available_tools(state) == ["web_search"]
    state["plan"] = {"version": 1}
    state["observations"].append({"plan_version": 1, "progress": True})
    assert allowed_actions(state, False) == ["tool_call"]
    state["observations"].append({"tool": "web_search", "progress": False})
    assert allowed_actions(state, False) == ["tool_call"]
    state["observations"].append({"tool": "read_source", "progress": True})
    assert allowed_actions(state, False) == ["tool_call", "revise_plan"]
    state["observations"].append({"plan_version": 2, "progress": False})
    assert allowed_actions(state, False) == ["tool_call"]


def test_first_plan_rejects_unobserved_candidate_url():
    url = "https://example.test/project"
    state = {
        "plan": None,
        "sources": {},
        "searches": {"fixture": {"results": [{"url": url, "title": "Fixture project"}]}},
        "observations": [],
        "findings": {},
    }
    decision = RevisePlan(
        kind="revise_plan",
        subjects=["Fixture project"],
        candidate_sources={"Fixture project": "https://example.test/other"},
        dimensions=["架构"],
        questions=[],
        reason="比较检索到的对象。",
    )
    assert "revise_plan" in allowed_actions(state, False)
    with pytest.raises(InvalidAction, match="候选 URL"):
        ground_plan(state, decision)
    grounded = decision.model_copy(update={"candidate_sources": {"Fixture project": url}})
    assert ground_plan(state, grounded).candidate_sources == grounded.candidate_sources


def submit_task(client: TestClient, **kwargs) -> dict:
    response = client.post(
        "/api/research/runs",
        json={
            "task": "比较搜索发现的两个研究执行框架。",
            "profile_id": "stepfun",
            **kwargs,
        },
    )
    assert response.status_code == 202, response.text
    return response.json()


SUBJECTS = ("Fixture A", "Fixture B")
DIMENSION = "任务规划"
URLS = {subject: f"https://example.test/{index}" for index, subject in enumerate(SUBJECTS)}
CLAIMS = dict(
    zip(
        SUBJECTS,
        (
            "Uses a fixed task list and advances the plan after tool observations.",
            "Records decisions and maintains a revisable next-step queue.",
        ),
        strict=True,
    )
)


def tool_action(tool: str, **args) -> dict:
    return {"kind": "tool_call", "tool": tool, "args": args}


async def fixture_search(args, state):
    assert args.query == "agent harness"
    return {
        "backend": "test",
        "results": [
            {"title": name, "url": url, "snippet": CLAIMS[name]} for name, url in URLS.items()
        ],
    }


async def fixture_read(args, state):
    subject = next(subject for subject, url in URLS.items() if args.url == url)
    return make_source(args.url, subject, [CLAIMS[subject]])


class DiscoveryGateway:
    def __init__(self, block_after_plan=False) -> None:
        self.block_after_plan = block_after_plan

    async def complete(self, profile_id, messages, timeout, *, research_action=False):
        context = json.loads(messages[-1].content)
        plan, sources = context["plan"], context["read_sources"]
        if self.block_after_plan and plan is not None:
            await asyncio.sleep(120)
        if not context["discovered_candidates"]:
            assert context["available_tools"] == ["web_search"]
            action = tool_action("web_search", query="agent harness")
        elif not plan or (sources and plan["version"] == 1):
            question = "初步核对计划方式。" if not plan else "增加对计划维护方式的核对。"
            by_title = {item["title"]: item["url"] for item in context["discovered_candidates"]}
            action = {
                "kind": "revise_plan",
                "subjects": list(by_title),
                "candidate_sources": by_title,
                "dimensions": [DIMENSION],
                "questions": [question],
                "reason": "依据发现的来源比较项目。",
            }
        elif missing := next(
            (url for url in URLS.values() if not any(item["url"] == url for item in sources)), None
        ):
            action = tool_action("read_source", url=missing)
        elif not context["saved_findings"]:
            action = tool_action(
                "save_findings",
                items=[
                    {
                        "subject": item["title"],
                        "dimension": DIMENSION,
                        "claim": item["excerpts"][0]["text"],
                        "citations": [
                            {"source_id": item["id"], "excerpt_id": item["excerpts"][0]["id"]}
                        ],
                    }
                    for item in sources
                ],
            )
        else:
            ids = [item["id"] for item in context["saved_findings"]]
            action = {
                "kind": "finish",
                "selected_finding_ids": ids,
                "conclusions": [
                    {
                        "dimension": DIMENSION,
                        "claim": "两者都维护任务计划，更新策略不同。",
                        "finding_ids": ids,
                    }
                ],
            }
        return ModelCompletion(json.dumps(action, ensure_ascii=False), "test")


def fixture_worker(block_after_plan: bool):
    import app.harness.loop as loop
    import app.worker as worker

    loop.tool_registry = lambda: tool_registry(search=fixture_search, read=fixture_read)
    worker.ModelGateway = lambda path: DiscoveryGateway(block_after_plan)
    worker.main()


async def test_report_api_and_budget(tmp_path, monkeypatch):
    db = tmp_path / "research.sqlite3"
    monkeypatch.setattr(settings, "research_db_path", db)
    monkeypatch.setattr(settings, "stepfun_api_key", "test-token")
    client = TestClient(create_app())
    store = Store(db)
    runner = Runner(store, DiscoveryGateway())
    runner.web_tools = tool_registry(search=fixture_search, read=fixture_read)

    run = submit_task(client)
    url = f"/api/research/runs/{run['id']}"
    assert client.get(f"{url}/report").status_code == 409
    await consume(store, runner, ttl=2, once=True)
    final = client.get(url).json()
    assert final["status"] == "succeeded", final
    assert final["usage"]["tool_calls"] == 3
    assert final["report_available"]
    assert "checkpoint" not in final
    events = client.get(f"{url}/events").json()
    assert next(item for item in events if item["type"] == "tool.completed")["tool"] == "web_search"
    assert [item["plan_version"] for item in events if item["type"] == "plan.revised"] == [1, 2]
    assert (
        next(item for item in events if item["type"] == "plan.revised")["candidate_sources"] == URLS
    )
    assert all(item["seq"] > 4 for item in client.get(f"{url}/events?after=4").json())
    report = client.get(f"{url}/report")
    assert report.status_code == 200
    assert URLS[SUBJECTS[0]] in report.text
    assert report.text.index("## 结论") < report.text.index("## 比较与发现")
    assert "两者都维护任务计划" in report.text
    assert "来源与摘录" in report.text
    assert report.headers["content-disposition"] == 'attachment; filename="report.md"'
    workspace = export_run(store, run["id"])
    assert (workspace / "report.md").read_text(encoding="utf-8") == report.text
    assert len(list((workspace / "raw").glob("*.txt"))) == 2

    short = submit_task(client, budget={"max_steps": 2, "max_model_calls": 3})
    await consume(store, runner, ttl=2, once=True)
    final = client.get(f"/api/research/runs/{short['id']}").json()
    assert final["status"] == "partial"
    assert final["usage"]["steps"] <= 2
    assert not final["report_available"]
    assert "没有已核验" in final["reason"]


async def test_retrieved_passages_support_conclusion_before_success(tmp_path):
    store = Store(tmp_path / "passages.sqlite3")
    evidence = "The model compacts conversation context near the token threshold."
    url = "https://example.invalid/context"
    source = make_source(
        url, "Context documentation", ["Unrelated introduction paragraph."] * 26 + [evidence]
    )
    assert all(excerpt["text"] != evidence for excerpt in source["excerpts"])
    dimensions = ["上下文管理"]
    subjects = ["Agent A"]

    class ScriptedGateway:
        async def complete(self, profile_id, messages, timeout, *, research_action=False):
            context = json.loads(messages[-1].content)
            observation = (
                context["recent_observations"][-1] if context["recent_observations"] else {}
            )
            plan = {
                "kind": "revise_plan",
                "subjects": subjects,
                "dimensions": dimensions,
                "questions": [],
                "reason": "验证可追溯的上下文结论。",
                "candidate_sources": {subjects[0]: url},
            }
            if not context["discovered_candidates"]:
                action = tool_action("web_search", query="agent harness")
            elif not context["plan"]:
                action = plan
            elif "plan_version" in observation:
                action = {"kind": "tool_call", "tool": "read_source", "args": {"url": url}}
            elif observation.get("tool") == "read_source":
                action = {
                    "kind": "tool_call",
                    "tool": "search_source",
                    "args": {"source_id": source["id"], "query": "compacts conversation"},
                }
            elif observation.get("tool") == "search_source":
                match = observation["matches"][0]
                assert match["text"] == evidence and match["id"] == "e27"
                action = {
                    "kind": "tool_call",
                    "tool": "save_findings",
                    "args": {
                        "items": [
                            {
                                "subject": subjects[0],
                                "dimension": dimensions[0],
                                "claim": "接近令牌阈值时压缩对话。",
                                "citations": [
                                    {"source_id": source["id"], "excerpt_id": match["id"]}
                                ],
                            }
                        ]
                    },
                }
            else:
                finding_id = context["saved_findings"][0]["id"]
                action = {"kind": "finish", "selected_finding_ids": [finding_id]}
                if observation.get("operation") == "finish":
                    assert observation["conclusion_issues"]
                    action["conclusions"] = [
                        {
                            "dimension": dimensions[0],
                            "claim": "该机制压缩对话以管理长会话的上下文。",
                            "finding_ids": [finding_id],
                        }
                    ]
            return ModelCompletion(json.dumps(action, ensure_ascii=False), "test")

    async def read(args, state):
        assert args.url == url
        return source

    async def search(args, state):
        return {
            "backend": "test",
            "results": [{"url": url, "title": subjects[0], "snippet": "Docs"}],
        }

    runner = Runner(store, ScriptedGateway())
    runner.web_tools = tool_registry(search=search, read=read)
    run = store.enqueue("调研 Agent A 的上下文。", "scripted", employee_spec().budget.model_dump())
    await consume(store, runner, ttl=2, once=True)
    assert store.get(run["id"])["status"] == "succeeded"
    assert any(item["type"] == "report.incomplete" for item in store.events(run["id"]))
    report = store.report(run["id"])
    assert "该机制压缩对话以管理长会话的上下文" in report
    assert "片段 e27" in report


def test_employee_concurrency_limit(tmp_path, monkeypatch):
    db = tmp_path / "concurrency.sqlite3"
    monkeypatch.setattr(settings, "research_db_path", db)
    monkeypatch.setattr(settings, "stepfun_api_key", "test-token")
    client = TestClient(create_app())
    store = Store(db)
    first = submit_task(client)
    second = submit_task(client)
    lease = store.claim("worker-1")
    assert lease.run_id == first["id"]
    assert store.claim("worker-2") is None
    store.finish(lease, "partial", {}, {"stage": "report", "type": "run.partial"})
    assert store.claim("worker-2").run_id == second["id"]


async def wait_for(predicate, timeout=12.0):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.03)


def stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.kill()
    process.wait(timeout=5)


async def test_worker_process_recovers_inflight_decision(tmp_path, monkeypatch):
    db = tmp_path / "restart.sqlite3"
    monkeypatch.setattr(settings, "research_db_path", db)
    monkeypatch.setattr(settings, "stepfun_api_key", "test-token")
    client = TestClient(create_app())
    run_id = submit_task(client)["id"]
    store = Store(db)
    env = {**os.environ, "RESEARCH_DB_PATH": str(db), "RESEARCH_LEASE_SECONDS": "1.5"}
    call_worker = (
        f"import runpy; runpy.run_path({str(Path(__file__).resolve())!r})['fixture_worker']"
    )
    first = subprocess.Popen([sys.executable, "-c", call_worker + "(True)"], env=env)
    try:
        await wait_for(lambda: store.get(run_id)["usage"]["model_calls"] == 3)
        pending_id = store.get(run_id)["pending"]["id"]
        assert store.get(run_id)["checkpoint"]["plan"]["version"] == 1
    finally:
        stop(first)

    second = subprocess.Popen([sys.executable, "-c", call_worker + "(False)"], env=env)
    try:
        await wait_for(lambda: store.get(run_id)["status"] in {"succeeded", "failed", "partial"})
    finally:
        stop(second)

    assert store.get(run_id)["status"] == "succeeded", store.events(run_id)
    events = store.events(run_id)
    assert any(item["type"] == "run.resumed" for item in events)
    assert any(
        item["type"] == "action.unknown" and item["action_id"] == pending_id for item in events
    )
    assert [
        item["attempt"]
        for item in events
        if item.get("action_id") == pending_id and item["type"] == "action.started"
    ] == [1, 2]
    assert [item["plan_version"] for item in events if item["type"] == "plan.revised"] == [1, 2]
    assert store.get(run_id)["usage"]["model_calls"] == store.get(run_id)["usage"]["steps"] + 1
