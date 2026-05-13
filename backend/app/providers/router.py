from app.core.config import settings
from app.models.schemas import ProviderName
from app.providers.anthropic import AnthropicProvider
from app.providers.base import LLMProvider
from app.providers.mock import MockProvider
from app.providers.openai_compatible import OpenAICompatibleProvider
from app.providers.gemini import GeminiProvider


class ProviderRouter:
    def __init__(self) -> None:
        self._providers: dict[ProviderName, LLMProvider] = {
            ProviderName.MOCK: MockProvider(),
            ProviderName.OPENAI: OpenAICompatibleProvider(
                name="openai",
                api_key=settings.openai_api_key,
                base_url=settings.openai_base_url,
                default_model=settings.openai_model,
            ),
            ProviderName.CLAUDE: AnthropicProvider(
                api_key=settings.anthropic_api_key,
                base_url=settings.anthropic_base_url,
                default_model=settings.anthropic_model,
            ),
            ProviderName.GEMINI: GeminiProvider(
                api_key=settings.gemini_api_key,
                base_url=settings.gemini_base_url,
                default_model=settings.gemini_model,
            ),
            ProviderName.DEEPSEEK: OpenAICompatibleProvider(
                name="deepseek",
                api_key=settings.deepseek_api_key,
                base_url=settings.deepseek_base_url,
                default_model=settings.deepseek_model,
            ),
        }

    def get(self, provider_name: ProviderName | None = None) -> LLMProvider:
        selected = provider_name or ProviderName(settings.default_model_provider)
        return self._providers[selected]

    def list_providers(self) -> list[dict[str, str]]:
        return [
            {"name": name.value, "default_model": provider.default_model}
            for name, provider in self._providers.items()
        ]
