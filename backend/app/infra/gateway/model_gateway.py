import asyncio
import ipaddress
import json
import math
import os
import socket
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.core.config import settings
from app.providers.base import ModelCompletion, ModelMessage

STEPFUN_HOSTS = {"api.stepfun.com", "api.stepfun.ai"}
CHAT_PATH = "/chat/completions"
RESPONSE_BYTES = 2 * 1024 * 1024
IPV6_TRANSLATION = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
TUN_FAKE_IPS = ipaddress.ip_network("198.18.0.0/15")


class ModelCallError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        retry_after: float | None = None,
        code: str = "model_error",
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after
        self.code = code
        self.status_code = status_code


class ProfileDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=100)
    provider: Literal["stepfun", "custom"]
    base_url: str = Field(min_length=1, max_length=2048)
    model: str = Field(min_length=1, max_length=200)
    api_key: SecretStr = Field(min_length=1, max_length=4096)

    @field_validator("api_key")
    @classmethod
    def validate_key(cls, value: SecretStr) -> SecretStr:
        key = value.get_secret_value().strip()
        if not key or any(not "!" <= char <= "~" for char in key):
            raise ValueError("API Key must contain printable ASCII characters without spaces")
        return SecretStr(key)


class PublicProfile(BaseModel):
    id: str
    name: str
    provider: Literal["stepfun", "custom"]
    base_url: str
    model: str
    configured: bool


def _loopback_hostname(hostname: str) -> bool:
    if hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def _endpoint_error(message: str) -> ModelCallError:
    return ModelCallError(message, code="model_endpoint_invalid")


def normalize_base_url(address: str, *, allow_loopback: bool) -> str:
    if any(ord(char) <= 32 or ord(char) == 127 for char in address):
        raise _endpoint_error("接口地址不能包含空格或控制字符。")
    try:
        url = httpx.URL(address)
    except httpx.InvalidURL:
        raise _endpoint_error("接口地址无效。") from None
    if (
        not url.host
        or url.userinfo
        or url.query
        or url.fragment
        or (url.port is not None and not 1 <= url.port <= 65535)
    ):
        raise _endpoint_error("接口地址须包含主机，且不能包含凭证、查询参数或片段。")
    hostname = url.raw_host.decode("ascii").lower().rstrip(".")
    if not hostname or "%" in hostname or "\\" in hostname:
        raise _endpoint_error("接口地址的主机名无效。")
    if url.scheme != "https" and not (
        url.scheme == "http" and allow_loopback and _loopback_hostname(hostname)
    ):
        raise _endpoint_error("接口地址需要使用 HTTPS。")
    if _loopback_hostname(hostname) and not allow_loopback:
        raise _endpoint_error("接口地址需要指向公开可访问的模型服务。")
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not _is_public(literal) and not (allow_loopback and literal.is_loopback):
            raise _endpoint_error("接口地址需要指向公开可访问的模型服务。")
    base_url = str(url.copy_with(host=hostname)).rstrip("/")
    return base_url if url.path.rstrip("/") else f"{base_url}/v1"


def _is_public(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            return _is_public(address.ipv4_mapped)
        if (
            address.sixtofour
            or address.teredo
            or any(address in network for network in IPV6_TRANSLATION)
        ):
            return False
        if address.is_site_local:
            return False
    return address.is_global and not address.is_multicast and not address.is_reserved


async def _pinned_endpoint(
    base_url: str, *, allow_loopback: bool, allow_fake_ip: bool = False
) -> tuple[httpx.URL, str, str]:
    normalized = normalize_base_url(base_url, allow_loopback=allow_loopback)
    url = httpx.URL(normalized if normalized.endswith(CHAT_PATH) else f"{normalized}{CHAT_PATH}")
    hostname = url.raw_host.decode("ascii")
    port = url.port or (443 if url.scheme == "https" else 80)
    try:
        records = await asyncio.get_running_loop().getaddrinfo(
            hostname, port, type=socket.SOCK_STREAM
        )
        addresses = list(dict.fromkeys(ipaddress.ip_address(record[4][0]) for record in records))
    except socket.gaierror:
        raise ModelCallError("无法解析模型服务地址。", retryable=True, code="model_dns") from None
    if not addresses:
        raise ModelCallError("无法解析模型服务地址。", retryable=True, code="model_dns")
    local = allow_loopback and _loopback_hostname(hostname)
    # Some explicit TUN proxies synthesize addresses in this benchmarking range.
    tun = url.scheme == "https" and (allow_fake_ip or (hostname in STEPFUN_HOSTS and port == 443))
    if not all(
        _is_public(address) or (local and address.is_loopback) or (tun and address in TUN_FAKE_IPS)
        for address in addresses
    ):
        raise _endpoint_error("接口地址解析到了不可访问的网络范围。")
    # Connect to the checked address. Keep the original host for HTTP routing and TLS verification.
    preferred = next((address for address in addresses if address.version == 4), addresses[0])
    return url.copy_with(host=str(preferred)), url.netloc.decode("ascii"), hostname


class ProfileStore:
    """Immutable model profiles. Runtime reads credentials by profile ID."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.key_path = self.path.with_name(f"{self.path.name}.model-key")
        with closing(self._connect()) as conn, conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS model_profiles (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    model TEXT NOT NULL,
                    encrypted_key BLOB NOT NULL
                )
            """)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def _cipher(self, *, allow_create: bool = False) -> Fernet:
        try:
            if not self.key_path.exists() and allow_create:
                with NamedTemporaryFile(dir=self.path.parent, delete=False) as temp:
                    temp.write(Fernet.generate_key())
                    temp_path = Path(temp.name)
                try:
                    os.replace(temp_path, self.key_path)
                finally:
                    temp_path.unlink(missing_ok=True)
            return Fernet(self.key_path.read_bytes())
        except (OSError, ValueError):
            raise ModelCallError("本地模型凭证无法读取。", code="model_credentials") from None

    @staticmethod
    def _builtins() -> list[dict]:
        try:
            stepfun_url = normalize_base_url(
                settings.stepfun_base_url,
                allow_loopback=settings.research_allow_local_model_endpoints,
            )
        except ModelCallError:
            stepfun_url = ""
        return [
            {
                "id": "stepfun",
                "name": "StepFun · 环境配置",
                "provider": "stepfun",
                "base_url": stepfun_url,
                "model": settings.stepfun_model,
                "configured": bool(settings.stepfun_api_key and stepfun_url),
            },
        ]

    def create(self, draft: ProfileDraft) -> dict:
        base_url = _draft_url(draft)
        profile = {
            "id": uuid4().hex,
            "name": draft.name,
            "provider": draft.provider,
            "base_url": base_url,
            "model": draft.model,
            "configured": True,
        }
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            first_profile = conn.execute("SELECT 1 FROM model_profiles LIMIT 1").fetchone() is None
            cipher = self._cipher(allow_create=first_profile)
            encrypted_key = cipher.encrypt(draft.api_key.get_secret_value().encode("ascii"))
            conn.execute(
                """INSERT INTO model_profiles (id, name, provider, base_url, model, encrypted_key)
                   VALUES (:id, :name, :provider, :base_url, :model, :encrypted_key)""",
                {**profile, "encrypted_key": encrypted_key},
            )
        return profile

    @staticmethod
    def _public_row(row: sqlite3.Row) -> dict:
        return {key: row[key] for key in ("id", "name", "provider", "base_url", "model")} | {
            "configured": True,
        }

    def list_public(self) -> list[dict]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM model_profiles ORDER BY rowid").fetchall()
        return self._builtins() + [self._public_row(row) for row in rows]

    def get_public(self, profile_id: str) -> dict | None:
        for profile in self._builtins():
            if profile["id"] == profile_id:
                return profile
        row = self._row(profile_id)
        return self._public_row(row) if row else None

    def resolve(self, profile_id: str) -> tuple[dict, str]:
        if profile_id == "stepfun":
            if not settings.stepfun_api_key:
                raise ModelCallError("StepFun 尚未配置 API Key。", code="model_credentials")
            profile = self._builtins()[0]
            if not profile["configured"]:
                raise _endpoint_error("StepFun 环境配置的接口地址无效。")
            return profile, settings.stepfun_api_key
        row = self._row(profile_id)
        if row is None:
            raise ModelCallError("找不到模型配置。", code="model_not_found")
        try:
            key = self._cipher().decrypt(row["encrypted_key"]).decode("ascii")
        except (InvalidToken, UnicodeError):
            raise ModelCallError("本地模型凭证无法解密。", code="model_credentials") from None
        return self._public_row(row), key

    def _row(self, profile_id: str) -> sqlite3.Row | None:
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT * FROM model_profiles WHERE id = ?", (profile_id,)
            ).fetchone()


def _draft_url(draft: ProfileDraft) -> str:
    base_url = normalize_base_url(
        draft.base_url, allow_loopback=settings.research_allow_local_model_endpoints
    )
    if draft.provider == "stepfun" and httpx.URL(base_url).host not in STEPFUN_HOSTS:
        raise _endpoint_error("请使用 StepFun 官方地址，第三方中转请选择自定义提供商。")
    return base_url


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            timestamp = parsedate_to_datetime(value)
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=UTC)
            seconds = (timestamp - datetime.now(UTC)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(0.0, seconds) if math.isfinite(seconds) else None


def _check_status(response: httpx.Response, *, structured_request: bool = False) -> None:
    status = response.status_code
    if response.is_success:
        return
    if status in (401, 403):
        raise ModelCallError(
            "模型拒绝了凭证或模型访问权限。", code="model_credentials", status_code=status
        )
    if structured_request and status in (400, 422):
        raise ModelCallError(
            "模型端点拒绝结构化输出请求。", code="model_format_request", status_code=status
        )
    if response.is_redirect:
        raise _endpoint_error("模型接口返回了重定向，请直接配置最终接口地址。")
    raise ModelCallError(
        f"模型请求失败（HTTP {status}）。",
        retryable=status in (408, 425, 429) or 500 <= status <= 599,
        retry_after=_retry_after(response.headers.get("retry-after")),
        code=f"model_http_{status}",
        status_code=status,
    )


@lru_cache(maxsize=8)
def open_profile_store(path: Path) -> ProfileStore:
    return ProfileStore(path)


class ModelGateway:
    def __init__(self, path: str | Path, profiles: ProfileStore | None = None) -> None:
        self.profiles = profiles or open_profile_store(Path(path).expanduser().resolve())

    async def complete(
        self,
        profile_id: str,
        messages: list[ModelMessage],
        timeout: float,
        *,
        research_action: bool = False,
    ) -> ModelCompletion:
        profile, api_key = self.profiles.resolve(profile_id)
        return await self._complete(
            profile, api_key, messages, timeout, research_action=research_action
        )

    async def test_draft(self, draft: ProfileDraft, timeout: float) -> ModelCompletion:
        profile = {"base_url": _draft_url(draft), "model": draft.model, "provider": draft.provider}
        return await self._complete(
            profile,
            draft.api_key.get_secret_value(),
            [ModelMessage("user", "请只回复 OK")],
            timeout,
        )

    async def _complete(
        self,
        profile: dict,
        api_key: str,
        messages: list[ModelMessage],
        timeout: float,
        *,
        research_action: bool = False,
    ) -> ModelCompletion:
        payload = {
            "model": profile["model"],
            "messages": [
                {"role": message.role, "content": message.content} for message in messages
            ],
        }
        try:
            async with asyncio.timeout(timeout):
                url, host, hostname = await _pinned_endpoint(
                    profile["base_url"],
                    allow_loopback=settings.research_allow_local_model_endpoints,
                    allow_fake_ip=settings.research_allow_fake_ip_model_endpoints,
                )
                if hostname in STEPFUN_HOSTS and profile["provider"] == "stepfun":
                    payload["max_tokens"] = 4096
                    if profile["model"] in {"step-3.5-flash", "step-5"}:
                        payload["reasoning_effort"] = "low"
                        if research_action:
                            payload["response_format"] = {"type": "json_object"}
                headers = {"Authorization": f"Bearer {api_key}", "Host": host}
                async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                    async with client.stream(
                        "POST",
                        url,
                        headers=headers,
                        json=payload,
                        extensions={"sni_hostname": hostname},
                    ) as response:
                        _check_status(response, structured_request="response_format" in payload)
                        content = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(content) + len(chunk) > RESPONSE_BYTES:
                                raise ModelCallError("模型响应过大。", code="model_response")
                            content.extend(chunk)
        except (TimeoutError, httpx.TimeoutException):
            raise ModelCallError("模型请求超时。", retryable=True, code="model_timeout") from None
        except httpx.RequestError:
            raise ModelCallError(
                "模型连接失败。", retryable=True, code="model_connection"
            ) from None

        try:
            data = json.loads(content)
            choice = data["choices"][0]
            message = choice["message"]["content"]
            finish_reason = choice.get("finish_reason")
            if research_action and finish_reason == "length" and message is None:
                message = ""
            if not isinstance(message, str) or (not message.strip() and finish_reason != "length"):
                raise ValueError("expected nonempty text content")
        except (ValueError, TypeError, KeyError, IndexError):
            raise ModelCallError("模型响应缺少有效的文本内容。", code="model_response") from None

        usage = data.get("usage")
        clean_usage = {
            field: usage[field]
            for field in ("prompt_tokens", "completion_tokens", "total_tokens")
            if isinstance(usage, dict) and type(usage.get(field)) is int and usage[field] >= 0
        }
        text = message.replace(api_key, "[redacted]") if api_key else message
        return ModelCompletion(
            text=text,
            model=profile["model"],
            raw={
                "usage": clean_usage,
                "finish_reason": finish_reason
                if finish_reason in ("stop", "length", "tool_calls", "content_filter")
                else None,
            },
        )
