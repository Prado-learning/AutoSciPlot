import asyncio
import json
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import research_routes
from app.core.config import settings
from app.employees.deep_researcher.employee import employee_spec, tool_registry
from app.harness.action_parser import InvalidAction
from app.harness.context_manager import allowed_actions, available_tools
from app.harness.loop import Runner, ground_plan
from app.infra.artifacts.export import export_run
from app.infra.gateway.model_gateway import ModelCallError
from app.infra.queue.worker import consume
from app.infra.state.sqlite import LeaseLost, Store
from app.infra.tools.registry import ToolError
from app.infra.tools.web import make_source
from app.main import create_app
from app.models.research import RevisePlan, ToolCall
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

    defaults = client.get("/api/research/read-settings").json()
    assert defaults["limits"]["max_sources"] == {"min": 1, "max": 36}
    assert client.post(
        "/api/research/runs",
        json={"task": "测试配置的读取数量。", "read_settings": {"max_sources": 37}},
    ).status_code == 422
    read_settings = {"max_sources": 2, "timeout_seconds": 12}
    run = submit_task(client, budget={"max_steps": 7}, read_settings=read_settings)
    url = f"/api/research/runs/{run['id']}"
    assert client.get(f"{url}/report").status_code == 409
    assert client.get(f"{url}/progress").json() == {
        "read_settings": read_settings,
        "plan": None,
        "sources": [],
        "findings": [],
        "source_count": 0,
        "finding_count": 0,
    }
    await consume(store, runner, ttl=2, once=True)
    final = client.get(url).json()
    assert final["status"] == "succeeded", final
    assert final["usage"]["steps"] == 7
    assert final["usage"]["tool_calls"] == 3
    assert final["report_available"]
    assert "checkpoint" not in final
    progress = client.get(f"{url}/progress").json()
    assert progress["read_settings"] == read_settings
    assert progress["plan"]["version"] == 2
    assert progress["source_count"] == progress["finding_count"] == 2
    sources = {source["id"]: source for source in progress["sources"]}
    for finding in progress["findings"]:
        ref = finding["citations"][0]
        source = sources[ref["source_id"]]
        assert "text" not in source
        assert {"id": ref["excerpt_id"], "text": finding["claim"]} in source["excerpts"]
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
    legacy = store.enqueue("旧任务不含读取配置。", "stepfun", employee_spec().budget.model_dump())
    url = f"/api/research/runs/{legacy['id']}/progress"
    assert client.get(url).json()["read_settings"] == {"max_sources": 36, "timeout_seconds": 60}


async def test_read_limit_blocks_new_fetch_but_allows_cache(tmp_path, monkeypatch):
    store = Store(tmp_path / "source-settings.sqlite3")
    spec = employee_spec()
    state = {
        "employee": spec.model_dump(),
        "plan": {"version": 1},
        "sources": {},
        "urls": {},
        "observations": [],
        "stalled": 0,
        "read_settings": {"max_sources": 1, "timeout_seconds": 5},
    }
    run_id = store.enqueue("测试资料读取设置。", "stepfun", spec.budget.model_dump(), state)["id"]
    lease = store.claim("reader")
    read_timeouts = []
    real_timeout = asyncio.timeout

    @asynccontextmanager
    async def recording_timeout(seconds):
        read_timeouts.append(seconds)
        async with real_timeout(seconds):
            yield

    monkeypatch.setattr(asyncio, "timeout", recording_timeout)
    runner = Runner(store, DiscoveryGateway())
    runner.web_tools = tool_registry(search=fixture_search, read=fixture_read)
    for url in (URLS[SUBJECTS[0]], URLS[SUBJECTS[1]], URLS[SUBJECTS[0]]):
        decision = ToolCall(kind="tool_call", tool="read_source", args={"url": url})
        action = store.stage(lease, "tool_call", decision.model_dump())
        run = store.get(run_id)
        assert not await runner.call_tool(lease, run, run["checkpoint"], action, decision)

    run = store.get(run_id)
    assert run["usage"]["tool_calls"] == len(run["checkpoint"]["sources"]) == 1
    assert read_timeouts == [5]
    events = store.events(run_id)
    tool_events = [item for item in events if item["type"].startswith("tool.")]
    assert [item["type"] for item in tool_events] == ["tool.completed", "tool.error", "tool.completed"]
    assert tool_events[1]["error_code"] == "source_limit"
    assert "已复用缓存" in tool_events[2]["message"]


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
    spec = employee_spec().model_copy(update={"max_concurrent_runs": 1})
    monkeypatch.setattr(research_routes, "employee_spec", lambda: spec)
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


def test_stale_worker_lease_fencing_rejects_late_writes(tmp_path, monkeypatch):
    now = 1000.0
    monkeypatch.setattr("app.infra.state.sqlite.time.time", lambda: now)
    store = Store(tmp_path / "fencing.sqlite3")
    run = store.enqueue(
        "测试过期租约写回拦截。",
        "stepfun",
        employee_spec().budget.model_dump(),
    )
    stale = store.claim("worker-old", ttl=30)
    assert stale is not None
    action = store.stage(stale, "decide", {"closing": False}, charge_decision=True)
    now += 30
    fresh = store.claim("worker-new", ttl=30)
    assert fresh is not None and fresh.epoch == stale.epoch + 1
    assert not store.renew(stale, ttl=30)
    with pytest.raises(LeaseLost):
        store.begin(stale, action["id"], "model")
    with pytest.raises(LeaseLost):
        store.commit(stale, action["id"], {}, {"stage": "model", "type": "model.decided"})
    with pytest.raises(LeaseLost):
        store.finish(stale, "failed", {}, {"stage": "model", "type": "run.failed"})
    assert store.get(run["id"])["status"] == "running"


async def test_retryable_429_recovers_and_fatal_401_fails_fast(tmp_path, monkeypatch):
    now = 1000.0
    monkeypatch.setattr("app.infra.state.sqlite.time.time", lambda: now)

    class Flaky429Gateway:
        def __init__(self):
            self.calls = 0

        async def complete(self, profile_id, messages, timeout, *, research_action=False):
            self.calls += 1
            if self.calls == 1:
                raise ModelCallError(
                    "模型请求失败（HTTP 429）。",
                    retryable=True,
                    retry_after=0.01,
                    code="model_http_429",
                    status_code=429,
                )
            return ModelCompletion(
                json.dumps(tool_action("web_search", query="agent harness")),
                "step-5",
                {"usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60}},
            )

    store = Store(tmp_path / "retry.sqlite3")
    run = store.enqueue(
        "测试 429 重试与 401 快速失败。",
        "stepfun",
        {"max_steps": 1, "max_model_calls": 3, "max_tool_calls": 1, "wall_seconds": 60},
    )
    gateway = Flaky429Gateway()
    runner = Runner(store, gateway)
    runner.web_tools = tool_registry(search=fixture_search, read=fixture_read)
    await consume(store, runner, ttl=5, once=True)
    waiting = store.get(run["id"])
    assert waiting["status"] == "retry_wait"
    assert waiting["retry_at"] > now
    now = waiting["retry_at"]
    await consume(store, runner, ttl=5, once=True)
    events = store.events(run["id"])
    assert any(
        item["type"] == "action.retry" and item.get("error_code") == "model_http_429"
        for item in events
    )
    assert any(
        item["type"] == "model.decided" and item.get("usage", {}).get("total_tokens") == 60
        for item in events
    )

    class AuthFailGateway:
        async def complete(self, profile_id, messages, timeout, *, research_action=False):
            raise ModelCallError(
                "模型拒绝了凭证或模型访问权限。",
                retryable=False,
                code="model_credentials",
                status_code=401,
            )

    bad = store.enqueue("测试 401 凭证失败。", "stepfun", employee_spec().budget.model_dump())
    await consume(store, Runner(store, AuthFailGateway()), ttl=5, once=True)
    final = store.get(bad["id"])
    assert final["status"] == "failed"
    assert final["usage"]["model_calls"] == 1
    assert store.events(bad["id"])[-1]["error_code"] == "model_credentials"


async def test_content_hash_dedup_blocked_hosts_and_lightweight_list(tmp_path):
    store = Store(tmp_path / "dedup.sqlite3")
    same_text = ["Identical README body explaining durable execution and sandbox isolation."]

    async def dup_read(args, state):
        if "docs.langchain.com" in args.url:
            raise ToolError("资料地址使用未配置的域名 docs.langchain.com。", code="host_not_allowed")
        return make_source(args.url, f"Doc {args.url[-1]}", same_text)

    class TwoUrlGateway:
        def __init__(self):
            self.step = 0

        async def complete(self, profile_id, messages, timeout, *, research_action=False):
            self.step += 1
            context = json.loads(messages[-1].content)
            if self.step == 1:
                action = tool_action("web_search", query="agent harness")
            elif self.step == 2:
                action = {
                    "kind": "revise_plan",
                    "subjects": ["Fixture A"],
                    "candidate_sources": {"Fixture A": URLS["Fixture A"]},
                    "dimensions": [DIMENSION],
                    "questions": [],
                    "reason": "核对去重与受阻域名记忆。",
                }
            elif self.step == 3:
                action = tool_action("read_source", url=URLS["Fixture A"])
            elif self.step == 4:
                action = tool_action("read_source", url=URLS["Fixture B"])
            elif self.step == 5:
                action = tool_action(
                    "read_source", url="https://docs.langchain.com/oss/python/langgraph/overview"
                )
            else:
                assert context.get("blocked_hosts") == ["docs.langchain.com"]
                assert len(context["read_source_index"]) == 1
                action = {"kind": "finish", "selected_finding_ids": []}
            return ModelCompletion(json.dumps(action, ensure_ascii=False), "step-5")

    runner = Runner(store, TwoUrlGateway())
    runner.web_tools = tool_registry(search=fixture_search, read=dup_read)
    run = store.enqueue("测试内容去重与受阻域名。", "stepfun", employee_spec().budget.model_dump())
    await consume(store, runner, ttl=5, once=True)

    finished = store.get(run["id"])
    assert len(finished["checkpoint"]["sources"]) == 1
    assert finished["checkpoint"]["blocked_hosts"] == ["docs.langchain.com"]
    events = store.events(run["id"])
    assert any(item.get("error_code") == "host_not_allowed" for item in events)
    listed = store.list_runs()
    assert len(listed) == 1 and "checkpoint" not in listed[0] and "reason" in listed[0]
