import json

import pytest

from app.harness.action_parser import InvalidAction, parse_action
from app.models.research import ToolCall

ACTION_JSON = json.dumps(
    {"kind": "tool_call", "tool": "web_search", "args": {"query": "Agent {SDK}"}}
)


@pytest.mark.parametrize(
    "tool", ["web_search", "read_source", "search_source", "save_finding", "save_findings"]
)
def test_decoder_normalizes_exact_tool_alias_envelope(tool: str) -> None:
    action = parse_action(json.dumps({"kind": tool, "args": {"query": "agent"}}))
    assert action.model_dump() == {"kind": "tool_call", "tool": tool, "args": {"query": "agent"}}


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "Save_Finding", "args": {}},
        {"kind": "unknown_tool", "args": {}},
        {"kind": "save_finding", "args": {}, "tool": "web_search"},
        {"kind": "save_findings", "args": []},
        {"kind": "web_search", "query": "agent"},
    ],
)
def test_decoder_does_not_guess_unknown_or_conflicting_aliases(payload: dict) -> None:
    with pytest.raises(InvalidAction) as raised:
        parse_action(json.dumps(payload))
    assert raised.value.code == "action_schema"


def test_decoder_rejects_canonical_and_alias_actions_in_the_same_reply() -> None:
    alias = json.dumps({"kind": "save_findings", "args": {"items": []}})
    with pytest.raises(InvalidAction) as raised:
        parse_action(f"{ACTION_JSON}\n{alias}")
    assert raised.value.code == "action_ambiguous"


@pytest.mark.parametrize(
    "text",
    [
        ACTION_JSON,
        f"```json\n{ACTION_JSON}\n```",
        f"下一步检索项目资料。\n```JSON\n{ACTION_JSON}\n```\n已确定检索动作。",
    ],
)
def test_decoder_accepts_one_valid_action(text: str) -> None:
    action = parse_action(text)
    assert isinstance(action, ToolCall)
    assert action.tool == "web_search"
    assert action.args == {"query": "Agent {SDK}"}


@pytest.mark.parametrize(
    "text",
    [
        f"{ACTION_JSON}\n{ACTION_JSON}",
        f"候选一：\n```json\n{ACTION_JSON}\n```\n候选二：{ACTION_JSON}",
    ],
)
def test_decoder_rejects_multiple_actions(text: str) -> None:
    with pytest.raises(InvalidAction) as raised:
        parse_action(text)
    assert raised.value.code == "action_ambiguous"


@pytest.mark.parametrize("text", [f"候选：[{ACTION_JSON}]", f'候选：{{"object":{ACTION_JSON}}}'])
def test_decoder_does_not_unwrap_nested_actions(text: str) -> None:
    with pytest.raises(InvalidAction):
        parse_action(text)


def test_decoder_reports_only_safe_field_diagnostics() -> None:
    with pytest.raises(InvalidAction) as raised:
        parse_action('{"kind":"tool_call","args":{},"secret-key-name":"secret-value"}')
    error = raised.value
    assert error.code == "action_schema"
    assert "tool_call.tool: missing" in error.issues
    assert "tool_call.<field>: extra_forbidden" in error.issues
    assert "secret" not in str(error)


def test_decoder_limits_text_size() -> None:
    with pytest.raises(InvalidAction) as raised:
        parse_action("m" * 32_769)
    assert raised.value.code == "action_too_long"


@pytest.mark.parametrize("value", ["NaN", "1e999", '"\\ud800"'])
def test_decoder_rejects_json_values_that_cannot_be_persisted(value: str) -> None:
    with pytest.raises(InvalidAction) as raised:
        parse_action(f'{{"kind":"tool_call","tool":"web_search","args":{{"query":{value}}}}}')
    assert raised.value.code == "action_json_value"
