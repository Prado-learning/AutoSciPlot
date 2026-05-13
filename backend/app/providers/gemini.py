import httpx

from app.core.config import settings
from app.providers.base import LLMProvider, ModelCompletion, ModelMessage, ProviderError


class GeminiProvider(LLMProvider):
    name = "gemini"

    def __init__(self, *, api_key: str | None, base_url: str, default_model: str) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.default_model = default_model

    async def complete(
        self, messages: list[ModelMessage], model: str | None = None
    ) -> ModelCompletion:
        if not self.api_key:
            raise ProviderError("Gemini API key is not configured")

        prompt = "\n\n".join(f"{message.role.upper()}:\n{message.content}" for message in messages)
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.3},
        }
        selected_model = model or self.default_model
        url = f"{self.base_url}/models/{selected_model}:generateContent"

        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            response = await client.post(url, params={"key": self.api_key}, json=payload)

        if response.status_code >= 400:
            raise ProviderError(f"Gemini request failed: {response.text}")

        data = response.json()
        candidates = data.get("candidates", [])
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        text = "\n".join(part.get("text", "") for part in parts)
        return ModelCompletion(text=text, model=selected_model, raw=data)
