import argparse
import asyncio
import logging

from app.core.config import settings
from app.harness.loop import Runner
from app.infra.gateway.model_gateway import ModelGateway
from app.infra.queue.worker import consume
from app.infra.state.sqlite import Store


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the AutoSciPlot research worker.")
    parser.add_argument(
        "--once", action="store_true", help="Process at most one currently claimable run."
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    concurrency = 1 if args.once else settings.research_worker_concurrency
    logging.getLogger(__name__).info("Research worker slots: %d", concurrency)
    store = Store(settings.research_db_path)
    runner = Runner(store, ModelGateway(store.path))
    try:
        asyncio.run(
            consume(
                store,
                runner,
                ttl=max(1.0, settings.research_lease_seconds),
                once=args.once,
                concurrency=concurrency,
            )
        )
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
