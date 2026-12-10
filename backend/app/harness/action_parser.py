import json
import re

from pydantic import ValidationError

from app.models.research import ACTION, Finish, RevisePlan, ToolCall

_MAX_CHARS = 32_768
_MAX_CANDIDATES = 128
_MAX_ISSUES = 4
_CONTAINER_START = re.compile(r"[\[{]")
_TOOL_KINDS = ("web_search", "read_source", "search_source", "save_finding", "save_findings")
_KNOWN_FIELDS = frozenset(
    {"revise_plan", "tool_call", "finish"}
    | set(RevisePlan.model_fields)
    | set(ToolCall.model_fields)
    | set(Finish.model_fields)
)
_DECODER = json.JSONDecoder()


class InvalidAction(ValueError):
    def __init__(
        self, message: str, *, code: str = "invalid_action", issues: tuple[str, ...] = ()
    ) -> None:
        super().__init__(message)
        self.code = code
        self.issues = issues


def _issue(error: dict) -> str:
    path = []
    for part in error["loc"][:5]:
        if isinstance(part, int):
            path.append(str(part))
        else:
            path.append(part if part in _KNOWN_FIELDS else "<field>")
    field = ".".join(path) or "<action>"
    return f"{field}: {error['type']}"


def _validate(candidate: object) -> RevisePlan | ToolCall | Finish:
    try:
        json.dumps(candidate, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError):
        raise InvalidAction("模型动作包含无效的 JSON 值。", code="action_json_value") from None

    if (
        isinstance(candidate, dict)
        and candidate.keys() == {"kind", "args"}
        and candidate["kind"] in _TOOL_KINDS
        and isinstance(candidate["args"], dict)
    ):
        # Tool authorization and argument validation still happen through the registry.
        candidate = {"kind": "tool_call", "tool": candidate["kind"], "args": candidate["args"]}

    try:
        return ACTION.validate_python(candidate)
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_context=False, include_input=False)
        issues = tuple(_issue(error) for error in errors[:_MAX_ISSUES])
        detail = "；".join(issues)
        raise InvalidAction(
            f"模型返回的动作未通过字段校验（{detail}）。",
            code="action_schema",
            issues=issues,
        ) from None


def parse_action(text: str) -> RevisePlan | ToolCall | Finish:
    if len(text) > _MAX_CHARS:
        raise InvalidAction("模型动作超过解析长度上限。", code="action_too_long")
    text = text.strip()
    if not text:
        raise InvalidAction("模型没有返回研究动作。", code="action_empty")

    try:
        whole, end = _DECODER.raw_decode(text)
    except (ValueError, RecursionError):
        pass
    else:
        if end == len(text):
            return _validate(whole)

    action = None
    schema_error = None
    offset = 0
    for _ in range(_MAX_CANDIDATES):
        start = _CONTAINER_START.search(text, offset)
        if start is None:
            break
        offset = start.start() + 1
        try:
            candidate, end = _DECODER.raw_decode(text, start.start())
        except (ValueError, RecursionError):
            continue
        # Skip the whole JSON value so nested action-shaped objects cannot be extracted.
        offset = end
        if not isinstance(candidate, dict):
            continue
        try:
            parsed = _validate(candidate)
        except InvalidAction as exc:
            if schema_error is None or "kind" in candidate:
                schema_error = exc
            continue
        if action is not None:
            raise InvalidAction(
                "模型返回了多个有效动作，无法确定执行哪一个。", code="action_ambiguous"
            )
        action = parsed
    else:
        if _CONTAINER_START.search(text, offset) is not None:
            raise InvalidAction("模型响应包含过多 JSON 片段。", code="action_too_many_fragments")

    if action is not None:
        return action
    if schema_error is not None:
        raise schema_error
    raise InvalidAction("模型未返回可解析的 JSON 动作对象。", code="action_json")
