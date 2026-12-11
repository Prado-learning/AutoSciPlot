from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.core.config import settings
from app.employees.deep_researcher.employee import checkpoint, employee_spec
from app.infra.artifacts.attachments import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    Attachment,
    AttachmentError,
    extract_sources,
    prepare_attachment,
)
from app.infra.gateway.model_gateway import ModelCallError, ModelGateway, open_profile_store
from app.infra.state.sqlite import Store
from app.models.research import (
    SOURCE_READ_LIMITS,
    ResearchHistoryPatch,
    SourceReadSettings,
    SubmitResearch,
    source_read_settings,
)

router = APIRouter(prefix="/research", tags=["research"])


@lru_cache(maxsize=4)
def open_store(path: Path) -> Store:
    return Store(path)


def research_store() -> Store:
    return open_store(settings.research_db_path.resolve())


ResearchStore = Annotated[Store, Depends(research_store)]


def public_run(run: dict) -> dict:
    fields = (
        "id",
        "status",
        "task",
        "title",
        "pinned",
        "profile_id",
        "usage",
        "budget",
        "created_at",
        "updated_at",
        "deadline_at",
        "retry_at",
        "report_available",
    )
    reason = run["reason"] if "reason" in run else run["checkpoint"].get("reason")
    view = {**{key: run[key] for key in fields}, "reason": reason}
    if attachments := run.get("checkpoint", {}).get("attachments"):
        view["attachments"] = attachments
    return view


def require_run(store: Store, run_id: str) -> dict:
    run = store.get(run_id)
    if run is None:
        raise HTTPException(404, "研究任务不存在。")
    return run


@router.get("/read-settings")
def get_read_settings() -> dict:
    return {
        "defaults": SourceReadSettings().model_dump(),
        "limits": SOURCE_READ_LIMITS,
        "search_backend": "brave" if settings.brave_search_api_key else "github",
    }


def _prepare_run(request: SubmitResearch, store: Store) -> tuple[dict, dict]:
    profile = open_profile_store(store.path).get_public(request.profile_id)
    if profile is None:
        raise HTTPException(404, "模型配置不存在。")
    if not profile["configured"]:
        raise HTTPException(409, "请先配置所选模型的 API Key。")
    spec = employee_spec()
    state = checkpoint()
    state["employee"] = spec.model_dump()
    state["read_settings"] = (request.read_settings or SourceReadSettings()).model_dump()
    defaults = spec.budget.model_dump()
    overrides = request.budget.model_dump(exclude_unset=True) if request.budget else {}
    budget = {key: min(value, overrides.get(key, value)) for key, value in defaults.items()}
    return state, budget


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
def submit_run(request: SubmitResearch, store: ResearchStore):
    state, budget = _prepare_run(request, store)
    return public_run(store.enqueue(request.task, request.profile_id, budget, state))


async def _multipart_stream(request: Request):
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_TOTAL_BYTES + 256 * 1024:
            raise HTTPException(413, "上传内容超过 20 MB。")
        yield chunk


async def _read_uploads(request: Request) -> tuple[SubmitResearch, list[Attachment]]:
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type != "multipart/form-data":
        raise HTTPException(415, "请使用 multipart/form-data 上传资料。")
    try:
        form = await MultiPartParser(
            request.headers,
            _multipart_stream(request),
            max_files=MAX_FILES,
            max_fields=1,
            max_part_size=48_000,
        ).parse()
    except MultiPartException:
        raise HTTPException(400, f"上传数据无效，最多可上传 {MAX_FILES} 个附件。") from None
    try:
        payload = form.get("payload")
        files = form.getlist("files")
        if len(form.getlist("payload")) != 1 or not isinstance(payload, str):
            raise HTTPException(422, "缺少研究任务参数。")
        if not files or any(not isinstance(file, UploadFile) for file in files):
            raise HTTPException(422, "请提供要读取的附件。")
        try:
            submission = SubmitResearch.model_validate_json(payload)
        except ValidationError:
            raise HTTPException(422, "研究任务或资料读取设置不符合要求。") from None
        attachments = []
        total_bytes = 0
        for file in files:
            data = await file.read(MAX_FILE_BYTES + 1)
            total_bytes += len(data)
            if total_bytes > MAX_TOTAL_BYTES:
                raise HTTPException(413, "附件合计不能超过 20 MB。")
            if len(data) > MAX_FILE_BYTES:
                raise HTTPException(413, "单个附件不能超过 8 MB。")
            prepared = await run_in_threadpool(prepare_attachment, file.filename or "", data)
            attachments.append(prepared)
        return submission, attachments
    finally:
        await form.close()


@router.post("/runs/with-files", status_code=status.HTTP_202_ACCEPTED)
async def submit_run_with_files(request: Request, store: ResearchStore):
    try:
        submission, attachments = await _read_uploads(request)
        state, budget = _prepare_run(submission, store)
        image_calls = sum(item.kind == "image" for item in attachments)
        if image_calls >= budget["max_model_calls"]:
            raise HTTPException(422, "模型调用预算不足以识读图片并启动研究。")
        state["sources"] = await extract_sources(
            attachments, ModelGateway(store.path), submission.profile_id
        )
    except AttachmentError as exc:
        raise HTTPException(422, str(exc)) from None
    except ModelCallError as exc:
        if exc.status_code in (400, 415, 422):
            raise HTTPException(422, "所选模型拒绝了图片输入，请选用支持图片理解的模型。") from None
        raise HTTPException(503 if exc.retryable else 422, str(exc)) from None
    except TimeoutError:
        raise HTTPException(504, "附件读取超时，请减少图片数量后重试。") from None
    state["attachments"] = [item.public() for item in attachments]
    run = store.enqueue(
        submission.task, submission.profile_id, budget, state, initial_model_calls=image_calls
    )
    return public_run(run)


@router.get("/runs")
def list_runs(store: ResearchStore, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return [public_run(run) for run in store.list_runs(limit)]


@router.get("/runs/{run_id}")
def get_run(run_id: str, store: ResearchStore):
    return public_run(require_run(store, run_id))


@router.patch("/runs/{run_id}/history")
def update_history(run_id: str, request: ResearchHistoryPatch, store: ResearchStore):
    changes = request.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(422, "请提供要修改的标题或置顶状态。")
    run = store.update_history(run_id, changes)
    if run is None:
        raise HTTPException(404, "历史任务不存在。")
    return public_run(run)


@router.delete("/runs/{run_id}/history", status_code=status.HTTP_204_NO_CONTENT)
def delete_history(run_id: str, store: ResearchStore):
    if not store.hide_from_history(run_id):
        raise HTTPException(404, "历史任务不存在。")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/runs/{run_id}/progress")
def get_progress(run_id: str, store: ResearchStore) -> dict:
    state = require_run(store, run_id)["checkpoint"]
    plan = state.get("plan")
    saved_findings = state.get("findings", {})
    saved_sources = state.get("sources", {})
    findings = [
        {
            **{key: item[key] for key in ("id", "subject", "dimension", "claim")},
            "citations": [
                {key: ref[key] for key in ("source_id", "excerpt_id")} for ref in item["citations"]
            ],
        }
        for item in list(saved_findings.values())[-100:]
    ]
    cited = {(ref["source_id"], ref["excerpt_id"]) for item in findings for ref in item["citations"]}
    sources = [
        {
            **{key: source[key] for key in ("id", "title", "url", "fetched_at")},
            "excerpts": [
                {"id": excerpt["id"], "text": excerpt["text"][:420]}
                for index, excerpt in enumerate(source["excerpts"])
                if index < 2 or (source["id"], excerpt["id"]) in cited
            ],
        }
        for source in saved_sources.values()
    ]
    return {
        "read_settings": source_read_settings(state).model_dump(),
        "plan": (
            {
                key: plan[key]
                for key in ("version", "subjects", "dimensions", "questions", "reason", "candidate_sources")
                if key in plan
            }
            if plan
            else None
        ),
        "sources": sources,
        "findings": findings,
        "source_count": len(saved_sources),
        "finding_count": len(saved_findings),
    }


@router.get("/runs/{run_id}/events")
def list_events(
    run_id: str,
    store: ResearchStore,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
):
    require_run(store, run_id)
    return store.events(run_id, after, limit)


@router.get("/runs/{run_id}/report")
def download_report(run_id: str, store: ResearchStore):
    require_run(store, run_id)
    report = store.report(run_id)
    if report is None:
        raise HTTPException(409, "当前任务还没有可下载的报告。")
    return Response(
        report,
        media_type="text/markdown",
        headers={"Content-Disposition": 'attachment; filename="report.md"'},
    )
