from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.core.config import settings
from app.employees.deep_researcher.employee import checkpoint, employee_spec
from app.infra.gateway.model_gateway import ProfileStore
from app.infra.state.sqlite import Store
from app.models.research import SubmitResearch

router = APIRouter(prefix="/research/runs", tags=["research"])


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
        "profile_id",
        "usage",
        "budget",
        "created_at",
        "updated_at",
        "deadline_at",
        "retry_at",
        "report_available",
    )
    return {**{key: run[key] for key in fields}, "reason": run["checkpoint"].get("reason")}


def require_run(store: Store, run_id: str) -> dict:
    run = store.get(run_id)
    if run is None:
        raise HTTPException(404, "研究任务不存在。")
    return run


@router.post("", status_code=status.HTTP_202_ACCEPTED)
def submit_run(request: SubmitResearch, store: ResearchStore):
    profile = ProfileStore(store.path).get_public(request.profile_id)
    if profile is None:
        raise HTTPException(404, "模型配置不存在。")
    if not profile["configured"]:
        raise HTTPException(409, "请先配置所选模型的 API Key。")
    spec = employee_spec()
    state = checkpoint()
    state["employee"] = spec.model_dump()
    defaults = spec.budget.model_dump()
    overrides = request.budget.model_dump(exclude_unset=True) if request.budget else {}
    budget = {key: min(value, overrides.get(key, value)) for key, value in defaults.items()}
    return public_run(store.enqueue(request.task, request.profile_id, budget, state))


@router.get("")
def list_runs(store: ResearchStore, limit: Annotated[int, Query(ge=1, le=100)] = 20):
    return [public_run(run) for run in store.list_runs(limit)]


@router.get("/{run_id}")
def get_run(run_id: str, store: ResearchStore):
    return public_run(require_run(store, run_id))


@router.get("/{run_id}/events")
def list_events(
    run_id: str,
    store: ResearchStore,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
):
    require_run(store, run_id)
    return store.events(run_id, after, limit)


@router.get("/{run_id}/report")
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
