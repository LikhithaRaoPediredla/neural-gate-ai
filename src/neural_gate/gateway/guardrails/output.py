"""Checks JSON answers against the format the client asked for."""

import json
import re
from typing import Any

from jsonschema import exceptions as schema_errors
from jsonschema.validators import validator_for
from referencing import Registry

from neural_gate.common.schemas.openai import ChatCompletionRequest, ChatMessage
from neural_gate.gateway.errors import GatewayError

MAX_REPORTED_ERRORS = 5
MAX_ERROR_CHARS = 300

_FENCED = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)


class InvalidJsonError(Exception):
    """The answer is not JSON, or does not match the schema."""


class JsonGuard:
    """Validates answers for one request."""

    def __init__(self, schema: dict[str, Any] | bool | None) -> None:
        self._validator = None
        if schema is None:
            return
        validator_class = validator_for(schema)
        try:
            validator_class.check_schema(schema)
        except schema_errors.SchemaError as exc:
            raise GatewayError(
                400,
                f"The JSON schema is invalid: {exc.message[:MAX_ERROR_CHARS]}",
                param="response_format",
                code="invalid_json_schema",
            ) from exc
        # An empty registry stops a schema from making the gateway fetch remote references.
        self._validator = validator_class(schema, registry=Registry())

    @classmethod
    def for_request(cls, request: ChatCompletionRequest) -> "JsonGuard | None":
        """Return a guard, or None when the client did not ask for JSON."""
        wanted = request.response_format or {}
        if wanted.get("type") == "json_object":
            return cls({"type": "object"})
        if wanted.get("type") == "json_schema":
            return cls((wanted.get("json_schema") or {}).get("schema"))
        return None

    def check(self, text: str | None) -> str:
        """Return the JSON text without code fences, or raise ``InvalidJsonError``."""
        fenced = _FENCED.match(text or "")
        cleaned = (fenced.group(1) if fenced else text or "").strip()
        try:
            value = json.loads(cleaned, parse_constant=_reject_constant)
        except ValueError as exc:
            raise InvalidJsonError(f"The answer is not valid JSON: {exc}") from exc
        if self._validator is None:
            return cleaned
        try:
            errors = sorted(self._validator.iter_errors(value), key=lambda error: list(map(str, error.path)))
        except Exception as exc:  # an unresolvable reference is only found while validating
            raise GatewayError(
                400,
                "The JSON schema cannot be used: a reference in it cannot be resolved",
                param="response_format",
                code="invalid_json_schema",
            ) from exc
        if errors:
            raise InvalidJsonError(
                "\n".join(
                    f"- {error.json_path}: {error.message[:MAX_ERROR_CHARS]}"
                    for error in errors[:MAX_REPORTED_ERRORS]
                )
            )
        return cleaned


def repair_request(request: ChatCompletionRequest, answer: str | None, problem: str) -> ChatCompletionRequest:
    """Ask for the answer again, showing the model what was wrong with it."""
    correction = (
        f"Your previous answer does not match the required JSON format:\n{problem}\n\n"
        "Send the corrected answer as JSON only, with no explanation and no code fences."
    )
    messages = [
        *request.messages,
        ChatMessage(role="assistant", content=answer or "(empty answer)"),
        ChatMessage(role="user", content=correction),
    ]
    return request.model_copy(update={"messages": messages})


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not allowed in JSON")
