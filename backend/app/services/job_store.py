from uuid import UUID

from app.models.schemas import FigureRequest, FigureResponse, JobRecord, JobStatus


class InMemoryJobStore:
    def __init__(self) -> None:
        self._jobs: dict[UUID, JobRecord] = {}

    def create(self, request: FigureRequest) -> JobRecord:
        job = JobRecord(status=JobStatus.QUEUED, request=request)
        self._jobs[job.id] = job
        return job

    def mark_running(self, job_id: UUID) -> None:
        self._jobs[job_id].status = JobStatus.RUNNING

    def mark_succeeded(self, job_id: UUID, response: FigureResponse) -> None:
        self._jobs[job_id].status = JobStatus.SUCCEEDED
        self._jobs[job_id].response = response

    def mark_failed(self, job_id: UUID, error: str) -> None:
        self._jobs[job_id].status = JobStatus.FAILED
        self._jobs[job_id].error = error

    def get(self, job_id: UUID) -> JobRecord | None:
        return self._jobs.get(job_id)
