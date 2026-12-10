from app.employees.deep_researcher.verifier import render_report, validate_conclusions
from app.models.research import Conclusion


def sample_report_state():
    sources = {
        "a": {
            "title": "Atlas 文档",
            "url": "https://example.com/atlas",
            "fetched_at": "2026-12-10",
            "excerpts": [{"id": "e1", "text": "支持交互式任务列表。"}],
        },
        "b": {
            "title": "Beacon 文档",
            "url": "https://example.com/beacon",
            "fetched_at": "2026-12-10",
            "excerpts": [
                {"id": "e1", "text": "支持审批计划。"},
                {"id": "e2", "text": "保存近期上下文。"},
            ],
        },
    }
    findings = {
        "a-plan": {
            "id": "a-plan",
            "subject": "Atlas",
            "dimension": "规划",
            "claim": "Atlas 以交互式任务列表表达计划。",
            "citations": [{"source_id": "a", "excerpt_id": "e1"}],
        },
        "b-plan": {
            "id": "b-plan",
            "subject": "Beacon",
            "dimension": "规划",
            "claim": "Beacon 在执行前要求审批计划。",
            "citations": [{"source_id": "b", "excerpt_id": "e1"}],
        },
        "b-context": {
            "id": "b-context",
            "subject": "Beacon",
            "dimension": "上下文",
            "claim": "Beacon 保存近期上下文。",
            "citations": [{"source_id": "b", "excerpt_id": "e2"}],
        },
    }
    state = {
        "plan": {"subjects": ["Atlas", "Beacon"], "dimensions": ["规划", "上下文"]},
        "sources": sources,
        "findings": findings,
    }
    return {"task": "比较两者的规划和上下文", "profile_id": "real"}, state, list(findings.values())


def test_conclusions_require_selected_same_dimension_evidence():
    _, state, findings = sample_report_state()
    comparison = Conclusion(
        dimension="规划", claim="规划差异是表达方式与审批环节。", finding_ids=["a-plan", "b-plan"]
    )
    context = Conclusion(
        dimension="上下文", claim="目前资料证实 Beacon 保存近期上下文。", finding_ids=["b-context"]
    )
    valid, issues = validate_conclusions(state, findings, [comparison, context])
    assert valid == [comparison, context]
    assert not issues

    one_sided = comparison.model_copy(update={"finding_ids": ["a-plan"]})
    cross_dimension = comparison.model_copy(update={"finding_ids": ["a-plan", "b-context"]})
    unselected = comparison.model_copy(update={"finding_ids": ["a-plan", "invented"]})
    valid, issues = validate_conclusions(state, findings, [one_sided, cross_dimension, unselected])
    assert not valid
    assert any("至少两个比较对象" in issue for issue in issues)
    assert any("本维度已选发现" in issue for issue in issues)
    assert any("上下文 尚无有效结论" in issue for issue in issues)


def test_report_has_cited_conclusions_and_bounded_fallback_before_details():
    run, state, findings = sample_report_state()
    report = render_report(
        run,
        state,
        findings,
        [],
        reason="找到的证据只能支持部分对比。",
        conclusions=[
            Conclusion(
                dimension="规划",
                claim="规划差异是表达方式与审批环节。",
                finding_ids=["a-plan", "b-plan"],
            )
        ],
    )
    assert report.index("## 结论") < report.index("## 比较与发现")
    summary = report.split("## 结论", 1)[1].split("## 研究范围", 1)[0]
    assert "规划差异是表达方式与审批环节。 [1] [2]" in summary
    assert "近期上下文。 [2]" in summary
    assert "横向差异仍待核验" in summary
    assert "1 个对象与维度的组合待核验" in summary
    assert "- Atlas / 上下文" in report
    assert "| 比较对象 | 规划 | 上下文 |" in report
    assert "1. [Atlas 文档](https://example.com/atlas)" in report
    assert report.count("[Beacon 文档](https://example.com/beacon)") == 1
    assert "来源 ID b，片段 e1、e2。" in report
    assert "支持交互式任务列表。" not in report
    assert "## 来源与摘录" in report


def test_no_evidence_is_explicit_in_conclusion():
    run, state, _ = sample_report_state()
    report = render_report(run, state, [], [], reason="未获取有效发现。")
    assert "## 结论" in report
    assert "目前无法形成可验证的结论" in report
    assert "## 来源与摘录" not in report
