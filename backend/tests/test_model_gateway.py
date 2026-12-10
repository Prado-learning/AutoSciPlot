import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from app.api.research_routes import router as research_router
from app.core.config import settings
from app.infra.gateway.model_gateway import (
    ModelCallError,
    ModelGateway,
    _pinned_endpoint,
    normalize_base_url,
)
from app.infra.gateway.routes import router
from app.providers.base import ModelMessage


@pytest.mark.parametrize(
    "address",
    [
        "https://10.1.2.3/v1",
        "https://[::ffff:127.0.0.1]/v1",
        "https://64.0.0.1/v1?with=query",
        "https://user:pass@example.com/v1",
        "http://example.com/v1",
    ],
)
def test_private_or_invalid_endpoints_are_rejected(address):
    with pytest.raises(ModelCallError, match="接口地址"):
        normalize_base_url(address, allow_loopback=False)


@pytest.mark.parametrize("path", ["/v1", "/v1/chat/completions"])
async def test_relay_profile_persists_and_test_call_uses_model_and_key(tmp_path, monkeypatch, path):
    key = "fake-only-test-key-at-rest"
    received = []

    async def reply(reader, writer):
        header = await reader.readuntil(b"\r\n\r\n")
        request_line, *header_lines = header.decode("ascii").splitlines()
        headers = httpx.Headers([line.split(": ", 1) for line in header_lines if line])
        body = json.loads(await reader.readexactly(int(headers["content-length"])))
        received.append((request_line, headers["authorization"], body["model"]))
        payload = json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode()
        response = f"HTTP/1.1 200 OK\r\nContent-Length: {len(payload)}\r\nConnection: close\r\n\r\n"
        writer.write(response.encode() + payload)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(reply, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    db_path = tmp_path / "research.sqlite3"
    monkeypatch.setattr(settings, "research_db_path", db_path)
    monkeypatch.setattr(settings, "research_allow_local_model_endpoints", True)
    app = FastAPI()
    app.include_router(router, prefix="/api")
    draft = {
        "name": "Relay",
        "base_url": f"http://127.0.0.1:{port}{path}",
        "model": "vendor/model",
        "provider": "custom",
        "api_key": key,
    }
    async with (
        server,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client,
    ):
        response = await client.post("/api/model-profiles", json=draft)
        assert response.status_code == 201
        profile_id = response.json()["id"]
        assert key not in response.text
        response = await client.get("/api/model-profiles")
        assert profile_id in response.text
        assert key not in response.text
        response = await client.post("/api/model-profiles/test", json={"profile_id": profile_id})
        assert response.json() == {"ok": True, "model": "vendor/model"}
        assert received == [("POST /v1/chat/completions HTTP/1.1", f"Bearer {key}", "vendor/model")]
    assert key.encode() not in db_path.read_bytes()
    assert Path(f"{db_path}.model-key").is_file()


async def test_resolved_private_address_is_checked_each_time(tmp_path, monkeypatch):
    async def getaddrinfo(*args, **kwargs):
        return [(2, 1, 6, "", ("169.254.169.254", 443))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(settings, "stepfun_api_key", "test-only-key")
    with pytest.raises(ModelCallError) as caught:
        await ModelGateway(tmp_path / "research.sqlite3").complete(
            "stepfun", [ModelMessage("user", "test")], 2.0
        )
    assert caught.value.code == "model_endpoint_invalid"


async def test_tun_opt_in_permits_synthetic_ips_for_https_hostnames_only(monkeypatch):
    async def fake_dns(*args, **kwargs):
        return [(2, 1, 6, "", ("198.18.0.104", 443))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", fake_dns)
    url, host, sni = await _pinned_endpoint("https://api.stepfun.com/v1", allow_loopback=False)
    assert str(url) == "https://198.18.0.104/v1/chat/completions"
    assert host == sni == "api.stepfun.com"
    with pytest.raises(ModelCallError):
        await _pinned_endpoint("https://relay.example/v1", allow_loopback=False)
    _, host, sni = await _pinned_endpoint(
        "https://relay.example/v1", allow_loopback=False, allow_fake_ip=True
    )
    assert host == sni == "relay.example"
    with pytest.raises(ModelCallError):
        await _pinned_endpoint("https://198.18.0.104/v1", allow_loopback=False, allow_fake_ip=True)

    async def private_dns(*args, **kwargs):
        return [(2, 1, 6, "", ("192.168.1.1", 443))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", private_dns)
    with pytest.raises(ModelCallError):
        await _pinned_endpoint("https://relay.example/v1", allow_loopback=False, allow_fake_ip=True)


async def test_invalid_profile_does_not_echo_key(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "research_db_path", tmp_path / "research.sqlite3")
    app = FastAPI()
    app.include_router(router, prefix="/api")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.post("/api/model-profiles", json={"api_key": "invalid-test-key"})
    assert response.status_code == 422
    assert "invalid-test-key" not in response.text


async def test_research_profiles_reject_retired_offline_demo(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "research_db_path", tmp_path / "research.sqlite3")
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.include_router(research_router, prefix="/api")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        response = await client.get("/api/model-profiles")
        assert response.status_code == 200
        assert [profile["id"] for profile in response.json()] == ["stepfun"]
        test = await client.post("/api/model-profiles/test", json={"profile_id": "demo"})
        submission = await client.post(
            "/api/research/runs", json={"task": "调研 Agent Harness 框架", "profile_id": "demo"}
        )
        assert test.status_code == submission.status_code == 404
