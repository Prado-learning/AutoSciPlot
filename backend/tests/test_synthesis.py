import json

import pytest

from app.employees.deep_researcher.employee import checkpoint
from app.employees.deep_researcher.synthesis import (
    MAX_SOURCES,
    SOURCE_TEXT_BUDGET,
    SynthesisError,
    synthesize_report,
)
from app.harness.loop import Runner
from app.infra.state.sqlite import BudgetExceeded, Store
from app.models.research import Budget
from app.providers.base import ModelCompletion

RUN = {"profile_id": "stepfun", "task": "依据官方材料比较 Coding Agent"}


class RecordingGateway:
    def __init__(self, text, *, finish="stop"):
        self.messages = []
        self.completion = ModelCompletion(text, "StepFun", {"finish_reason": finish})

    async def complete(self, profile, messages, timeout, *, research_action):
        assert profile == "stepfun"
        assert timeout == 30
        assert research_action is False
        self.messages = messages
        return self.completion


def source(number=1, *, text="这是工具已保存的完整的官方说明。"):
    return {"url": f"https://example.com/{number}", "title": f"官方说明 {number}", "text": text}


@pytest.mark.asyncio
async def test_synthesizes_from_stored_body_and_restores_canonical_links():
    body = "a" * 18000 + "\n\n靠后位置说明维护计划和保存恢复点。"
    state = {"sources": {"one": source(text=body), "two": source(2)}}
    gateway = RecordingGateway("```markdown\n## 结论\n两者的计划更新机制有区别 [s1] [S2]。\n```")

    result = await synthesize_report(RUN, state, gateway, 30)

    evidence = json.loads(gateway.messages[1].content)["已读资料"]
    assert evidence[0]["text"] == body
    assert "## 结论" in result.markdown
    assert "[S1] [S2]" in result.markdown
    assert "[官方说明 1](https://example.com/1)" in result.markdown
    assert result.model == "StepFun"


@pytest.mark.asyncio
async def test_evidence_budget_retains_late_material():
    text = "a" * 20_000 + "The final paragraph has meaningful evidence."
    state = {"sources": {str(index): source(index, text=text) for index in range(10)}}
    gateway = RecordingGateway("## 结论\n已从官方资料核对这个机制 [S1]。", finish="length")

    result = await synthesize_report(RUN, state, gateway, 30)

    evidence = json.loads(gateway.messages[1].content)["已读资料"]
    assert len(evidence) == MAX_SOURCES
    assert sum(len(item["text"]) for item in evidence) <= SOURCE_TEXT_BUDGET
    assert all("meaningful evidence" in item["text"] for item in evidence)
    assert result.truncated and "模型输出达到长度上限" in result.markdown


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [" ", "## 结论\n没有出处。", "有效 [S1]。虚构 [S9]。"])
async def test_rejects_empty_or_untraceable_reports(body):
    gateway = RecordingGateway(body)
    with pytest.raises(SynthesisError):
        await synthesize_report(RUN, {"sources": {"one": source()}}, gateway, 30)


@pytest.mark.asyncio
async def test_does_not_call_model_without_stored_readable_sources():
    gateway = RecordingGateway("无关内容")
    with pytest.raises(SynthesisError, match="没有可用于成稿"):
        await synthesize_report(RUN, {"sources": {"one": source(text=" ")}}, gateway, 30)
    assert not gateway.messages


async def test_requeues_direct_report_after_decision_budget_exhaustion(tmp_path):
    class Gateway:
        async def complete(self, profile, messages, timeout, *, research_action):
            assert profile == "stepfun"
            assert research_action is False
            return ModelCompletion("## 结论\n已比较任务的两份来源 [S1] [S2]。", "step-5")

    store = Store(tmp_path / "direct-report.sqlite3")
    record = store.enqueue(
        RUN["task"], RUN["profile_id"], Budget(max_steps=1, max_model_calls=2).model_dump()
    )
    lease = store.claim("original")
    store.stage(lease, "decide", {}, charge_decision=True)
    state = {**checkpoint(), "sources": {"one": source(), "two": source(2)}}
    store.finish(lease, "partial", state, {}, "旧报告")
    with pytest.raises(BudgetExceeded, match="max_steps"):
        store.requeue_partial(record["id"], {})

    store.requeue_partial(record["id"], {}, synthesis_only=True)
    await Runner(store, Gateway()).run(store.claim("synthesis-worker"))

    finished = store.get(record["id"])
    assert finished["status"] == "succeeded"
    assert finished["usage"] == {"steps": 1, "model_calls": 1, "tool_calls": 0}
    assert "## 结论" in store.report(record["id"])
    assert store.events(record["id"])[-1]["mode"] == "direct_markdown"
