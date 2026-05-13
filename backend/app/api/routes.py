from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException

from app.agents.research_figure_agent import ResearchFigureAgent
from app.models.schemas import FigureRequest, FigureResponse, JobRecord
from app.providers.router import ProviderRouter
from app.services.job_store import InMemoryJobStore

router = APIRouter(tags=["agent"])
provider_router = ProviderRouter()
agent = ResearchFigureAgent(provider_router=provider_router)
job_store = InMemoryJobStore()


@router.get("/providers")
async def list_providers() -> list[dict[str, str]]:
    return provider_router.list_providers()


@router.post("/figures", response_model=FigureResponse)
async def create_figure(request: FigureRequest) -> FigureResponse:
    return await agent.run(request)


@router.post("/jobs", response_model=JobRecord)
async def create_job(request: FigureRequest, background_tasks: BackgroundTasks) -> JobRecord:
    job = job_store.create(request)
    background_tasks.add_task(_run_job, job.id, request)
    return job


@router.get("/jobs/{job_id}", response_model=JobRecord)
async def get_job(job_id: UUID) -> JobRecord:
    job = job_store.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


async def _run_job(job_id: UUID, request: FigureRequest) -> None:
    job_store.mark_running(job_id)
    try:
        response = await agent.run(request)
        job_store.mark_succeeded(job_id, response)
    except Exception as exc:  # noqa: BLE001 - background tasks must persist the failure.
        job_store.mark_failed(job_id, str(exc))
