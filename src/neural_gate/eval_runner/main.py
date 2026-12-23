"""Evaluation runner entry point."""

import asyncio
import signal

import httpx
from sqlalchemy.exc import DBAPIError

from neural_gate.common.core.config import get_settings
from neural_gate.common.core.logger import logger
from neural_gate.common.db.session import close_database
from neural_gate.eval_runner.runner import EvalRunner

POLL_SECONDS = 1.0
REQUEST_TIMEOUT_SECONDS = 180.0


async def main() -> None:
    stop = asyncio.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(signum, stop.set)
    logger.info("Evaluation runner started")
    async with httpx.AsyncClient(
        base_url=get_settings().gateway_url, timeout=REQUEST_TIMEOUT_SECONDS
    ) as client:
        runner = EvalRunner(client)
        while not stop.is_set():
            try:
                busy = await runner.run_next()
            except (DBAPIError, OSError) as exc:
                logger.warning(f"Cannot look for evaluations: {exc!r}")
                busy = False
            if not busy:
                await asyncio.sleep(POLL_SECONDS)
    await close_database()


if __name__ == "__main__":
    asyncio.run(main())
