"""Trace export and consumption against a real Redis."""

import os
import uuid

import pytest
from redis.asyncio import Redis
from sqlalchemy.exc import DBAPIError

from neural_gate.common.schemas.trace import RequestTrace
from neural_gate.gateway import tracing
from neural_gate.gateway.tracing import TraceExporter
from neural_gate.trace_worker.consumer import TraceConsumer

pytestmark = pytest.mark.stack


def trace(request_id: str) -> RequestTrace:
    return RequestTrace(request_id, 1, "t", "auto", False)


class BadRowError(Exception):
    sqlstate = "22003"


class Store:
    """Collects rows; can refuse one row, or be down."""

    def __init__(self) -> None:
        self.ids: list[str] = []
        self.poison = ""
        self.down = False

    async def __call__(self, rows) -> None:
        if self.down:
            raise OSError("down")
        if any(row["request_id"] == self.poison for row in rows):
            raise DBAPIError("insert", {}, BadRowError())
        self.ids += [row["request_id"] for row in rows]


@pytest.fixture
async def redis():
    client = Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/1"), decode_responses=True)
    yield client
    await client.aclose()


@pytest.fixture
async def stream(redis, monkeypatch):
    name = f"traces-{uuid.uuid4().hex}"
    monkeypatch.setattr(tracing, "STREAM_NAME", name)
    yield name
    await redis.delete(name)


async def export(redis, *ids: str) -> None:
    exporter = TraceExporter(redis)
    for request_id in ids:
        exporter.submit(trace(request_id))
    exporter.start()
    await exporter.stop()


async def test_traces_are_stored_and_removed_from_the_stream(redis, stream):
    store = Store()
    consumer = TraceConsumer(redis, "a", store, stream)
    await consumer.ensure_group()
    await consumer.ensure_group()
    await export(redis, "1", "2", "3")
    assert await consumer.process_once() == 3
    assert store.ids == ["1", "2", "3"]
    assert await redis.xlen(stream) == 0
    assert await consumer.process_once() == 0


async def test_nothing_is_lost_while_the_database_is_down(redis, stream):
    store = Store()
    consumer = TraceConsumer(redis, "a", store, stream)
    await consumer.ensure_group()
    await export(redis, "1")
    store.down = True
    with pytest.raises(OSError):
        await consumer.process_once()
    store.down = False
    assert await consumer.process_once() == 1
    assert store.ids == ["1"]


async def test_bad_entries_do_not_block_good_ones(redis, stream):
    store = Store()
    store.poison = "2"
    consumer = TraceConsumer(redis, "a", store, stream)
    await consumer.ensure_group()
    await export(redis, "1", "2", "3")
    await redis.xadd(stream, {"trace": "not json"})
    assert await consumer.process_once() == 4
    assert store.ids == ["1", "3"]
    assert await redis.xlen(stream) == 0
