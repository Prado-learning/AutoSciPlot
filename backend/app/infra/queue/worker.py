import asyncio
import logging
import sqlite3
from uuid import uuid4

from app.harness.loop import Runner
from app.infra.state.sqlite import Lease, Store

LOGGER = logging.getLogger(__name__)


async def keep_lease(store: Store, lease: Lease, ttl: float) -> None:
    while True:
        await asyncio.sleep(ttl / 3)
        try:
            renewed = await asyncio.to_thread(store.renew, lease, ttl)
        except sqlite3.Error as exc:
            LOGGER.warning("Lease renew failed for run %s: %s", lease.run_id, exc)
            continue
        if not renewed:
            return


async def consume(
    store: Store, runner: Runner, *, ttl: float, once: bool = False, concurrency: int = 1
) -> None:
    if concurrency < 1:
        raise ValueError("Worker concurrency must be positive.")
    if once or concurrency == 1:
        await _consume_slot(store, runner, ttl=ttl, once=once)
        return
    async with asyncio.TaskGroup() as slots:
        for _ in range(concurrency):
            slots.create_task(_consume_slot(store, runner, ttl=ttl, once=False))


async def _consume_slot(store: Store, runner: Runner, *, ttl: float, once: bool) -> None:
    owner = uuid4().hex
    while True:
        try:
            lease = await asyncio.to_thread(store.claim, owner, ttl)
        except sqlite3.Error as exc:
            LOGGER.warning("Claim failed, retrying shortly: %s", exc)
            if once:
                return
            await asyncio.sleep(0.5)
            continue
        if lease is None:
            if once:
                return
            await asyncio.sleep(0.4)
            continue
        LOGGER.info("Claimed run %s", lease.run_id)
        run = asyncio.create_task(runner.run(lease))
        heartbeat = asyncio.create_task(keep_lease(store, lease, ttl))
        try:
            done, _ = await asyncio.wait((run, heartbeat), return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.error("Worker error while processing run %s: %s", lease.run_id, exc)
        finally:
            for task in (run, heartbeat):
                if not task.done():
                    task.cancel()
            await asyncio.gather(run, heartbeat, return_exceptions=True)
        if once:
            return
