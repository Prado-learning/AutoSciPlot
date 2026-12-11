from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError


class ToolError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        retry_after: float | None = None,
        fatal: bool = False,
        code: str = "tool_error",
    ):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after
        self.fatal = fatal
        self.code = code


@dataclass(frozen=True)
class Tool:
    args: type[BaseModel]
    handle: Callable[[BaseModel, dict], Awaitable[dict]]
    external: bool = True


class ToolRegistry:
    def __init__(self, tools: dict[str, Tool]):
        self.tools = tools

    def authorize(self, name: str, arguments: dict, allowed: list[str]) -> tuple[Tool, BaseModel]:
        if name not in allowed or name not in self.tools:
            raise ToolError("该岗位未授权此工具。")
        tool = self.tools[name]
        try:
            args = tool.args.model_validate(arguments)
        except ValidationError as exc:
            raise ToolError("工具参数不符合协议，请使用已声明的字段。") from exc
        return tool, args
