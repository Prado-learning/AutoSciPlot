import httpx

from app.core.config import settings
from app.providers.base import LLMProvider, ModelCompletion, ModelMessage, ProviderError


class OpenAICompatibleProvider(LLMProvider):
    def __init__(
        self,
        *,
        name: str,
        api_key: str | None,
        base_url: str,
        default_model: str,
    ) -> None:
        self.name = name
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model

    async def complete(
        self, messages: list[ModelMessage], model: str | None = None
    ) -> ModelCompletion:
        if not self.api_key:
            raise ProviderError(f"{self.name} API key is not configured")

        payload = {
            "model": model or self.default_model,
            "messages": [{"role": message.role, "content": message.content} for message in messages],
            "temperature": 0.3,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}

        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
            )

        if response.status_code >= 400:
            raise ProviderError(f"{self.name} request failed: {response.text}")

        data = response.json()
        text = data["choices"][0]["message"]["content"]
        return ModelCompletion(text=text, model=payload["model"], raw=data)
