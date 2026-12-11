import asyncio
from contextlib import suppress

import pytest

from app.infra.queue.worker import consume
from app.infra.state.sqlite import Store
from app.models.research import Budget


@pytest.mark.parametrize(
    ("concurrency", "employee_limit", "once", "overlap"),
    [(2, 3, False, 2), (3, 2, False, 2), (3, 3, True, 1)],
)
async def test_worker_runs_distinct_tasks_within_slot_and_role_limits(
    tmp_path, concurrency, employee_limit, once, overlap
):
    store = Store(tmp_path / "research.sqlite3")
    checkpoint = {"employee": {"id": "deep_researcher", "max_concurrent_runs": employee_limit}}
    for number in range(3):
        store.enqueue(f"Compare source {number}", "test", Budget().model_dump(), checkpoint)

    entered = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()
    active = set()
    started = set()
    done = set()
    peak = 0

    class RecordingRunner:
        async def run(self, lease):
            nonlocal peak
            assert lease.run_id not in started
            started.add(lease.run_id)
            active.add(lease.run_id)
            peak = max(peak, len(active))
            if len(active) == overlap:
                entered.set()
            try:
                await release.wait()
                store.finish(lease, "succeeded", checkpoint, {"type": "run.succeeded"})
                done.add(lease.run_id)
                if len(done) == (1 if once else 3):
                    finished.set()
            finally:
                active.remove(lease.run_id)

    worker = asyncio.create_task(
        consume(store, RecordingRunner(), ttl=10, once=once, concurrency=concurrency)
    )
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        assert sum(run["status"] == "running" for run in store.list_runs()) == overlap
        if employee_limit < concurrency:
            assert store.claim("quota-probe") is None
        release.set()
        await asyncio.wait_for(finished.wait(), timeout=5)
        if once:
            await asyncio.wait_for(worker, timeout=5)
            assert sum(run["status"] == "queued" for run in store.list_runs()) == 2
        assert peak == overlap
    finally:
        worker.cancel()
        with suppress(asyncio.CancelledError):
            await worker
