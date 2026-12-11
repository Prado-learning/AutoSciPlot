import json
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AutoSciPlot"
    app_version: str = "0.1.0"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    default_model_provider: str = "mock"

    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4.1"

    anthropic_api_key: str | None = None
    anthropic_base_url: str = "https://api.anthropic.com"
    anthropic_model: str = "claude-3-7-sonnet-latest"

    gemini_api_key: str | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_model: str = "gemini-1.5-pro"

    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"

    request_timeout_seconds: float = 60.0

    research_db_path: Path = Path("storage/research.sqlite3")
    stepfun_api_key: str | None = None
    stepfun_base_url: str = "https://api.stepfun.com/v1"
    stepfun_model: str = "step-3.5-flash"
    research_allow_local_model_endpoints: bool = False
    research_allow_fake_ip_model_endpoints: bool = False
    brave_search_api_key: str | None = None
    github_token: str | None = None
    research_allowed_hosts: str = (
        "github.com,raw.githubusercontent.com,docs.github.com,openai.com,developers.openai.com,"
        "platform.openai.com,learn.chatgpt.com,code.claude.com,docs.anthropic.com,anthropic.com,"
        "platform.claude.com,cursor.com,docs.cursor.com,docs.grok.com,geminicli.com,aider.chat,"
        "arxiv.org,huggingface.co,developers.google.com,deepseek.com,www.deepseek.com,"
        "docs.langchain.com"
    )
    research_lease_seconds: float = 30.0
    research_worker_concurrency: int = Field(default=2, ge=1, le=16)

    @property
    def cors_origin_list(self) -> list[str]:
        value = self.cors_origins.strip()
        if value.startswith("["):
            decoded = json.loads(value)
            if isinstance(decoded, list):
                return [str(origin).strip() for origin in decoded if str(origin).strip()]
        return [origin.strip() for origin in value.split(",") if origin.strip()]

    @property
    def research_source_hosts(self) -> set[str]:
        return {host.strip().lower().rstrip(".") for host in self.research_allowed_hosts.split(",") if host.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
