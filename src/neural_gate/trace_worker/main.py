"""Trace worker entry point."""

import asyncio
import signal
import socket

from neural_gate.common.core.logger import logger
from neural_gate.common.db.session import close_database
from neural_gate.common.redis_client import close_redis, get_redis
from neural_gate.trace_worker.consumer import TraceConsumer


async def main() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    logger.info("Trace worker started")
    await TraceConsumer(get_redis(), socket.gethostname()).run(stop)
    await close_redis()
    await close_database()
    logger.info("Trace worker stopped")


if __name__ == "__main__":
    asyncio.run(main())
