"""Structured JSON logging. Every line passes through the PII redactor."""

import functools
import json
import sys
import time
import traceback
from collections.abc import Awaitable, Callable
from typing import Any, ParamSpec, TypeVar

from loguru import logger
from starlette_context import context

from neural_gate.common.core.config import get_settings
from neural_gate.common.pii.redactor import redact_value

P = ParamSpec("P")
R = TypeVar("R")


def _build_record(record: dict[str, Any]) -> dict[str, Any]:
    """Convert a Loguru record to the ECS-style structure shared by all services."""
    fields = {k: v for k, v in record["extra"].items() if k != "json_line"}
    entry: dict[str, Any] = {
        "@timestamp": record["time"].isoformat(),
        "message": record["message"],
        "service": get_settings().service_name,
        "log": {
            "level": record["level"].name,
            "origin": {"path": record["name"], "line": record["line"], "function": record["function"]},
        },
    }
    if context.exists():
        entry["requestId"] = context.get("X-Request-ID")
    entry.update(fields)
    if record["exception"] is not None:
        exc = record["exception"]
        entry["error"] = {
            "type": exc.type.__name__ if exc.type else None,
            "stack": "".join(traceback.format_exception(exc.type, exc.value, exc.traceback)),
        }
    return redact_value(entry)


def json_formatter(record: Any) -> str:
    """Render the record as one JSON line.

    Loguru treats a formatter's return value as a template, so the JSON is stored in
    ``extra`` and referenced, which avoids escaping its braces.
    """
    record["extra"]["json_line"] = json.dumps(_build_record(record), default=str, ensure_ascii=False)
    return "{extra[json_line]}\n"


def setup_logging() -> None:
    """Configure the process-wide logger."""
    settings = get_settings()
    logger.remove()
    if settings.log_json:
        logger.add(sys.stderr, level=settings.log_level.upper(), format=json_formatter, diagnose=False)
    else:
        logger.add(
            sys.stderr,
            level=settings.log_level.upper(),
            filter=_redact_message,
            colorize=True,
            diagnose=False,
        )


def _redact_message(record: Any) -> bool:
    record["message"] = redact_value(record["message"])
    return True


def log(*, timed: bool = False) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    """Log failures, and optionally duration, of an async function.

    Not for the request hot path: the gateway logs one summary line per request instead.
    """

    def decorator(func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            start = time.perf_counter()
            try:
                return await func(*args, **kwargs)
            except Exception:
                logger.exception(f"'{func.__qualname__}' failed")
                raise
            finally:
                if timed:
                    elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
                    logger.bind(function=func.__qualname__, elapsed_ms=elapsed_ms).info("Function timed")

        return wrapper

    return decorator


setup_logging()

__all__ = ["log", "logger", "setup_logging"]
