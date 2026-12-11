import json

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from app.core.config import settings
from app.infra.gateway.model_gateway import (
    ModelCallError,
    ModelGateway,
    ProfileDraft,
    PublicProfile,
    open_profile_store,
)
from app.providers.base import ModelMessage

router = APIRouter(prefix="/model-profiles", tags=["model-profiles"])


async def _read_payload(request: Request) -> dict:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(415, "模型配置需要使用 application/json。")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 32 * 1024:
            raise HTTPException(413, "模型配置内容过大。")
        raw.extend(chunk)
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(422, "模型配置 JSON 无效。") from None
    if not isinstance(payload, dict):
        raise HTTPException(422, "模型配置必须是 JSON 对象。")
    return payload


def _draft(data: dict) -> ProfileDraft:
    try:
        return ProfileDraft.model_validate(data)
    except ValidationError:
        # Validation responses must never echo the key or an invalid input body.
        raise HTTPException(422, "请检查提供商、接口地址、模型名称、显示名称和 API Key。") from None


@router.get("", response_model=list[PublicProfile])
def list_profiles() -> list[dict]:
    return open_profile_store(settings.research_db_path.expanduser().resolve()).list_public()


@router.post("", response_model=PublicProfile, status_code=201)
async def save_profile(request: Request) -> dict:
    draft = _draft(await _read_payload(request))
    try:
        return open_profile_store(settings.research_db_path.expanduser().resolve()).create(draft)
    except ModelCallError as error:
        raise HTTPException(422, str(error)) from None


@router.post("/test")
async def test_profile(request: Request) -> dict:
    payload = await _read_payload(request)
    gateway = ModelGateway(settings.research_db_path)
    timeout = min(settings.request_timeout_seconds, 30.0)
    try:
        if set(payload) == {"profile_id"} and isinstance(payload["profile_id"], str):
            completion = await gateway.complete(
                payload["profile_id"], [ModelMessage("user", "请只回复 OK")], timeout
            )
        else:
            completion = await gateway.test_draft(_draft(payload), timeout)
    except ModelCallError as error:
        status = 404 if error.code == "model_not_found" else 422
        raise HTTPException(status, str(error)) from None
    return {"ok": True, "model": completion.model}
