import httpx

from app.core.config import settings
from app.providers.base import LLMProvider, ModelCompletion, ModelMessage, ProviderError


class AnthropicProvider(LLMProvider):
    name = "claude"

    def __init__(self, *, api_key: str | None, base_url: str, default_model: str) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model

    async def complete(
        self, messages: list[ModelMessage], model: str | None = None
    ) -> ModelCompletion:
        if not self.api_key:
            raise ProviderError("Anthropic API key is not configured")

        system_messages = [message.content for message in messages if message.role == "system"]
        chat_messages = [
            {"role": message.role, "content": message.content}
            for message in messages
            if message.role in {"user", "assistant"}
        ]
        payload = {
            "model": model or self.default_model,
            "max_tokens": 2048,
            "temperature": 0.3,
            "system": "\n\n".join(system_messages),
            "messages": chat_messages,
        }
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }

        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            response = await client.post(f"{self.base_url}/v1/messages", json=payload, headers=headers)

        if response.status_code >= 400:
            raise ProviderError(f"Anthropic request failed: {response.text}")

        data = response.json()
        text = "\n".join(block.get("text", "") for block in data.get("content", []))
        return ModelCompletion(text=text, model=payload["model"], raw=data)
