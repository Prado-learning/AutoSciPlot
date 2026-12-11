from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict


Role = Literal["system", "user", "assistant"]


class TextPart(TypedDict):
    type: Literal["text"]
    text: str


class ImageURL(TypedDict):
    url: str
    detail: NotRequired[Literal["low", "high", "auto"]]


class ImagePart(TypedDict):
    type: Literal["image_url"]
    image_url: ImageURL


@dataclass(frozen=True)
class ModelMessage:
    role: Role
    content: str | list[TextPart | ImagePart]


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
