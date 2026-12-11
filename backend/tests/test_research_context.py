import json

from app.employees.deep_researcher.employee import checkpoint, employee_spec
from app.harness.context_manager import messages


def test_first_discovery_context_has_no_candidate_inputs() -> None:
    state = checkpoint()
    employee = employee_spec()
    state["employee"] = employee.model_dump()
    task = "调研主流 Agent Harness 框架的架构。"
    request = messages(
        {"task": task, "budget": {}, "usage": {}},
        state,
        employee.prompt,
        closing=False,
        repair=None,
    )
    data = json.loads(request[1].content)

    assert data["task"] == task
    assert data["available_tools"] == ["web_search"]
    assert data["plan"] is None
    assert data["discovered_candidates"] == data["read_sources"] == []
    assert "allowed_read_hosts" not in data


def _state() -> dict:
    return {
        "plan": {"subjects": ["Atlas", "Beacon"], "dimensions": ["规划", "工具"]},
        "employee": {"tools": ["read_source", "search_source", "save_findings"]},
        "observations": [],
        "sources": {
            f"s-{i}": {
                "id": f"s-{i}",
                "title": f"source {i}",
                "url": f"https://example.test/{i}",
                "excerpts": [{"id": f"e-{j}", "text": f"excerpt {j}"} for j in range(24)],
            }
            for i in range(7)
        },
        "findings": {
            "f-1": {
                "id": "f-1",
                "subject": "Atlas",
                "dimension": "规划",
                "claim": "Atlas records plans.",
                "citations": [{"source_id": "s-6", "excerpt_id": "e-1"}],
            }
        },
    }


def test_cached_read_restores_older_source_to_the_full_excerpt_view() -> None:
    state = _state()
    state["observations"].append({"tool": "read_source", "source_id": "s-0", "progress": False})
    request = messages(
        {"task": "compare", "budget": {}, "usage": {}}, state, "role", closing=False, repair=None
    )
    data = json.loads(request[1].content)

    assert [s["id"] for s in data["read_sources"]] == ["s-0", "s-6", "s-5", "s-4"]
    assert [len(s["excerpts"]) for s in data["read_sources"]] == [20, 5, 5, 5]
    assert data["latest_read"] == {
        "source_id": "s-0",
        "has_new_evidence": False,
        "has_saved_finding": False,
    }
    assert data["coverage"][0] == {
        "dimension": "规划",
        "covered_subjects": ["Atlas"],
        "missing_subjects": ["Beacon"],
    }
    assert data["coverage"][1]["missing_subjects"] == ["Atlas", "Beacon"]
    assert {s["id"] for s in data["read_source_index"] if s["has_saved_finding"]} == {"s-6"}
    assert "search_source" in request[0].content
    assert "Use save_findings" in request[0].content


def test_stalled_context_exposes_read_aliases_and_an_explicit_exit() -> None:
    state = _state()
    alias = "https://example.test/duplicate"
    state["urls"] = {alias: "s-0"}
    state["stalled"] = 3
    request = messages(
        {"task": "compare", "budget": {}, "usage": {}}, state, "role", closing=False, repair=None
    )

    data = json.loads(request[1].content)
    assert data["already_read_urls"] == [alias]
    assert "finish" in data["allowed_actions"]
    assert "specific unread source" in request[0].content
    assert "or finish with the evidence already available" in request[0].content


def test_search_source_matches_stay_in_context_with_original_ids() -> None:
    state = _state()
    matches = [{"id": "e-72", "text": "Atlas can compact context."}]
    state["observations"].append({"tool": "search_source", "source_id": "s-1", "matches": matches})
    request = messages(
        {"task": "compare", "budget": {}, "usage": {}}, state, "role", closing=False, repair=None
    )
    data = json.loads(request[1].content)

    assert data["read_sources"][0]["id"] == "s-1"
    assert data["recent_observations"][-1]["matches"] == matches
    assert "latest search_source matches" in request[0].content


def test_closing_requests_conclusions_with_finding_ids() -> None:
    request = messages(
        {"task": "compare", "budget": {}, "usage": {}}, _state(), "role", closing=True, repair=None
    )
    assert json.loads(request[1].content)["allowed_actions"] == ["finish"]
    assert (
        '"conclusions":[{"dimension":"...","claim":"...","finding_ids":[...]}]'
        in request[0].content
    )


def test_blocked_hosts_are_exposed_to_prevent_repeat_errors() -> None:
    state = _state()
    state["blocked_hosts"] = ["docs.langchain.com"]
    request = messages(
        {"task": "compare", "budget": {}, "usage": {}}, state, "role", closing=False, repair=None
    )
    data = json.loads(request[1].content)
    assert data["blocked_hosts"] == ["docs.langchain.com"]
    assert "blocked_hosts" in request[0].content
