from app.providers.base import LLMProvider, ModelCompletion, ModelMessage


class MockProvider(LLMProvider):
    name = "mock"
    default_model = "mock-sciplot"

    async def complete(
        self, messages: list[ModelMessage], model: str | None = None
    ) -> ModelCompletion:
        user_text = "\n".join(message.content for message in messages if message.role == "user")
        preview = user_text[:240].replace("\n", " ")
        text = (
            "Plan: produce a concise multi-panel scientific figure with a title, labeled axes, "
            "a workflow strip, and a visual hierarchy suitable for peer review. "
            f"Brief excerpt: {preview}"
        )
        return ModelCompletion(text=text, model=model or self.default_model, raw={"mock": True})
