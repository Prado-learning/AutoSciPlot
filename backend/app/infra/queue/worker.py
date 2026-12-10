import asyncio
import logging
from uuid import uuid4

from app.harness.loop import Runner
from app.infra.state.sqlite import Lease, Store

LOGGER = logging.getLogger(__name__)


async def keep_lease(store: Store, lease: Lease, ttl: float) -> None:
    while True:
        await asyncio.sleep(ttl / 3)
        if not store.renew(lease, ttl):
            return


async def consume(store: Store, runner: Runner, *, ttl: float, once: bool = False) -> None:
    owner = uuid4().hex
    while True:
        lease = store.claim(owner, ttl)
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
        finally:
            for task in (run, heartbeat):
                if not task.done():
                    task.cancel()
            await asyncio.gather(run, heartbeat, return_exceptions=True)
        if once:
            return
