"""Sends traces to Redis Streams from a bounded in-memory buffer.

Requests only append to the buffer, so tracing can never slow or fail them. If Redis
falls behind, the buffer fills and further traces are dropped and counted.
"""

import asyncio
import json

from redis.asyncio import Redis
from redis.exceptions import RedisError

from neural_gate.common.core.logger import logger
from neural_gate.common.schemas.trace import STREAM_NAME, RequestTrace

BUFFER_SIZE = 10_000
BATCH_SIZE = 200
MAX_STREAM_LENGTH = 200_000
MAX_BACKOFF_SECONDS = 5.0
FLUSH_TIMEOUT_SECONDS = 5.0


class TraceExporter:
    def __init__(self, redis: Redis, buffer_size: int = BUFFER_SIZE) -> None:
        self._redis = redis
        self._queue: asyncio.Queue[RequestTrace] = asyncio.Queue(buffer_size)
        self._task: asyncio.Task[None] | None = None
        self.dropped = 0

    def submit(self, trace: RequestTrace) -> None:
        """Queue a trace without waiting."""
        try:
            self._queue.put_nowait(trace)
        except asyncio.QueueFull:
            self.dropped += 1
            if self.dropped == 1 or self.dropped % 1000 == 0:
                logger.bind(dropped=self.dropped).error("Trace buffer full, dropping traces")

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="trace-exporter")

    async def stop(self) -> None:
        """Flush what is buffered, for a limited time, then stop."""
        if self._task is None:
            return
        try:
            await asyncio.wait_for(self._queue.join(), FLUSH_TIMEOUT_SECONDS)
        except TimeoutError:
            logger.bind(lost=self._queue.qsize()).error("Stopped before all traces were sent")
        self._task.cancel()

    async def _run(self) -> None:
        while True:
            batch = [await self._queue.get()]
            while len(batch) < BATCH_SIZE and not self._queue.empty():
                batch.append(self._queue.get_nowait())
            await self._send(batch)
            for _ in batch:
                self._queue.task_done()

    async def _send(self, batch: list[RequestTrace]) -> None:
        delay = 0.1
        while True:
            try:
                async with self._redis.pipeline(transaction=False) as pipe:
                    for trace in batch:
                        fields = {"trace": json.dumps(trace.as_dict(), ensure_ascii=False)}
                        pipe.xadd(STREAM_NAME, fields, maxlen=MAX_STREAM_LENGTH, approximate=True)
                    await pipe.execute()
                return
            except (RedisError, OSError, TimeoutError) as exc:
                # A resend can duplicate traces; the worker ignores repeated request IDs.
                logger.warning(f"Could not send traces, retrying: {exc!r}")
                await asyncio.sleep(delay)
                delay = min(MAX_BACKOFF_SECONDS, delay * 2)
