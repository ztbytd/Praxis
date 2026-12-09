import asyncio
import logging

from praxis_core.config import get_settings
from praxis_core.db import dispose_engine, get_session_factory
from praxis_core.execution import ToolExecutor
from praxis_core.logging import configure_logging
from praxis_core.redis import close_redis, get_redis
from praxis_core.services.approvals import ApprovalService
from praxis_core.services.recovery import RecoveryService

logger = logging.getLogger(__name__)


async def expire_approvals() -> int:
    async with get_session_factory()() as session:
        return await ApprovalService(session, ToolExecutor()).expire_pending()


async def process_recoveries() -> int:
    async with get_session_factory()() as session:
        return await RecoveryService(session, ToolExecutor()).process_pending()


async def worker_loop() -> None:
    settings = get_settings()
    retry_seconds = min(settings.worker_heartbeat_seconds, 5)
    logger.info("Praxis worker started")
    try:
        while True:
            try:
                await get_redis().ping()
                expired = await expire_approvals()
                recovered = await process_recoveries()
                logger.info(
                    "Worker heartbeat",
                    extra={
                        "expired_approvals": expired,
                        "processed_recoveries": recovered,
                    },
                )
                await asyncio.sleep(settings.worker_heartbeat_seconds)
            except Exception:
                logger.exception("Worker cannot reach Redis; retrying")
                await asyncio.sleep(retry_seconds)
    finally:
        await close_redis()
        await dispose_engine()


def run() -> None:
    configure_logging()
    try:
        asyncio.run(worker_loop())
    except KeyboardInterrupt:
        logger.info("Praxis worker stopped")


if __name__ == "__main__":
    run()
