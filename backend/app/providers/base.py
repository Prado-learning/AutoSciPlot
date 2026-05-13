from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal


Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class ModelMessage:
    role: Role
    content: str


@dataclass(frozen=True)
class ModelCompletion:
    text: str
    model: str
    raw: dict | None = None


class ProviderError(RuntimeError):
    pass


class LLMProvider(ABC):
    name: str
    default_model: str

    @abstractmethod
    async def complete(self, messages: list[ModelMessage], model: str | None = None) -> ModelCompletion:
        raise NotImplementedError
