"""One row per gateway request, written by the trace worker."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, Column, DateTime, Float, Index, Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


class Trace(SQLModel, table=True):
    """No foreign key to team: a trace must be storable even after its team is gone."""

    __tablename__ = "trace"
    __table_args__ = (
        Index("ix_trace_created_at", "created_at"),
        Index("ix_trace_team_id_created_at", "team_id", "created_at"),
        Index("ix_trace_session_id", "session_id", postgresql_where="session_id <> ''"),
    )

    request_id: str = Field(sa_column=Column(Text, primary_key=True))
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    team_id: int = Field(sa_column=Column(Integer, nullable=False))
    team_name: str = Field(sa_column=Column(Text, nullable=False))
    session_id: str = Field(sa_column=Column(Text, nullable=False))
    requested_model: str = Field(sa_column=Column(Text, nullable=False))
    stream: bool = Field(sa_column=Column(Boolean, nullable=False))
    strategy: str = Field(sa_column=Column(Text, nullable=False))
    provider: str = Field(sa_column=Column(Text, nullable=False))
    model: str = Field(sa_column=Column(Text, nullable=False))
    status: str = Field(sa_column=Column(Text, nullable=False))
    status_code: int = Field(sa_column=Column(Integer, nullable=False))
    error: str = Field(sa_column=Column(Text, nullable=False))
    prompt_tokens: int = Field(sa_column=Column(Integer, nullable=False))
    completion_tokens: int = Field(sa_column=Column(Integer, nullable=False))
    usage_estimated: bool = Field(sa_column=Column(Boolean, nullable=False))
    cost_micro_inr: int = Field(sa_column=Column(BigInteger, nullable=False))
    latency_ms: float = Field(sa_column=Column(Float, nullable=False))
    first_token_ms: float = Field(sa_column=Column(Float, nullable=False))
    overhead_ms: float = Field(sa_column=Column(Float, nullable=False))
    judge_ms: float = Field(default=0.0, sa_column=Column(Float, nullable=False, server_default="0"))
    cache_hit: bool = Field(sa_column=Column(Boolean, nullable=False))
    fallback: bool = Field(sa_column=Column(Boolean, nullable=False))
    pii_redacted: int = Field(sa_column=Column(Integer, nullable=False))
    json_repaired: bool = Field(sa_column=Column(Boolean, nullable=False, server_default="false"))
    prompt_name: str = Field(sa_column=Column(Text, nullable=False, server_default=""))
    prompt_version: int = Field(sa_column=Column(Integer, nullable=False, server_default="0"))
    attempts: list[dict[str, Any]] = Field(sa_column=Column(JSONB, nullable=False))
