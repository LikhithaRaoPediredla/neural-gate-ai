"""Moves traces from Redis Streams to Postgres in batches."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import fields
from datetime import datetime
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError, ResponseError
from sqlalchemy.exc import DBAPIError, IntegrityError

from neural_gate.common.core.logger import logger
from neural_gate.common.db.repositories.trace_repository import TraceRepository
from neural_gate.common.db.session import get_session_factory
from neural_gate.common.schemas.trace import STREAM_NAME, RequestTrace

GROUP = "trace-writers"
BATCH_SIZE = 500
BLOCK_MS = 500
RECLAIM_IDLE_MS = 30_000
MAX_BACKOFF_SECONDS = 10.0

Row = dict[str, Any]
Writer = Callable[[list[Row]], Awaitable[None]]

_FIELDS = {f.name for f in fields(RequestTrace)}


async def write_to_database(rows: list[Row]) -> None:
    async with get_session_factory()() as session:
        await TraceRepository(session).add_many(rows)
        await session.commit()


def parse_row(message: dict[str, str]) -> Row | None:
    """Decode one message. Unreadable ones return None so they cannot block the queue."""
    try:
        raw = json.loads(message["trace"])
        trace = RequestTrace(**{key: value for key, value in raw.items() if key in _FIELDS})
        return {**trace.as_dict(), "created_at": datetime.fromisoformat(trace.created_at)}
    except (KeyError, TypeError, ValueError) as exc:
        logger.error(f"Skipping an unreadable trace: {exc!r}")
        return None


class TraceConsumer:
    """Acknowledges messages only after they are stored, so a crash loses nothing."""

    def __init__(
        self, redis: Redis, consumer: str, write: Writer = write_to_database, stream: str = STREAM_NAME
    ) -> None:
        self._redis = redis
        self._consumer = consumer
        self._write = write
        self._stream = stream

    async def run(self, stop: asyncio.Event) -> None:
        delay = 0.5
        while not stop.is_set():
            try:
                await self.ensure_group()
                while not stop.is_set():
                    await self.process_once()
                    delay = 0.5
            except (RedisError, OSError, TimeoutError, DBAPIError) as exc:
                logger.warning(f"Trace storage unavailable, retrying in {delay:g}s: {exc!r}")
                await asyncio.sleep(delay)
                delay = min(MAX_BACKOFF_SECONDS, delay * 2)

    async def ensure_group(self) -> None:
        try:
            await self._redis.xgroup_create(self._stream, GROUP, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def process_once(self) -> int:
        """Store one batch and return how many messages were handled."""
        messages = await self._own_pending() or await self._abandoned() or await self._new()
        if not messages:
            return 0
        rows = [row for _, message in messages if (row := parse_row(message))]
        await self._store(rows)
        ids = [message_id for message_id, _ in messages]
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.xack(self._stream, GROUP, *ids)
            pipe.xdel(self._stream, *ids)
            await pipe.execute()
        return len(messages)

    async def _store(self, rows: list[Row]) -> None:
        if not rows:
            return
        try:
            await self._write(rows)
        except DBAPIError as exc:
            if exc.connection_invalidated or not _is_data_error(exc):
                raise
            if len(rows) == 1:
                logger.bind(request_id=rows[0]["request_id"]).error(
                    f"Dropping a trace Postgres refused: {exc!r}"
                )
                return
            # One bad row must not lose the rest: split until it is found.
            middle = len(rows) // 2
            await self._store(rows[:middle])
            await self._store(rows[middle:])

    async def _own_pending(self) -> list[tuple[str, dict[str, str]]]:
        """Messages this consumer read earlier but failed to store."""
        return await self._read("0", block=None)

    async def _new(self) -> list[tuple[str, dict[str, str]]]:
        return await self._read(">", block=BLOCK_MS)

    async def _read(self, position: str, block: int | None) -> list[tuple[str, dict[str, str]]]:
        response = await self._redis.xreadgroup(
            GROUP, self._consumer, {self._stream: position}, count=BATCH_SIZE, block=block
        )
        if not response:
            return []
        streams = response.values() if isinstance(response, dict) else [entry[1] for entry in response]
        return [(message_id, message or {}) for batch in streams for message_id, message in _flatten(batch)]

    async def _abandoned(self) -> list[tuple[str, dict[str, str]]]:
        """Messages held by a worker that died."""
        result = await self._redis.xautoclaim(
            self._stream, GROUP, self._consumer, RECLAIM_IDLE_MS, count=BATCH_SIZE
        )
        return [(message_id, message or {}) for message_id, message in result[1]]


def _flatten(batch: Any) -> list[tuple[str, dict[str, str]]]:
    """RESP3 nests messages one level deeper than RESP2."""
    if batch and isinstance(batch[0], list):
        return [message for inner in batch for message in inner]
    return batch


def _is_data_error(exc: DBAPIError) -> bool:
    """SQLSTATE classes 22 (bad data) and 23 (constraint) will fail again on retry."""
    if isinstance(exc, IntegrityError):
        return True
    return str(getattr(exc.orig, "sqlstate", "") or "")[:2] in ("22", "23")
