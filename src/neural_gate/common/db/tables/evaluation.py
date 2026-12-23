"""Datasets, evaluation runs and their results."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


class Dataset(SQLModel, table=True):
    __tablename__ = "dataset"
    __table_args__ = (UniqueConstraint("team_id", "name", name="uq_dataset_team_name"),)

    id: int | None = Field(default=None, sa_column=Column(Integer, primary_key=True, autoincrement=True))
    team_id: int = Field(sa_column=Column(Integer, ForeignKey("team.id", ondelete="CASCADE"), nullable=False))
    name: str = Field(sa_column=Column(Text, nullable=False))
    cases: list[dict[str, Any]] = Field(sa_column=Column(JSONB, nullable=False))


class EvalRun(SQLModel, table=True):
    """Also the work queue: the runner picks up queued rows. Cases are copied, so a run never changes."""

    __tablename__ = "eval_run"
    __table_args__ = (Index("ix_eval_run_status", "status"),)

    id: int | None = Field(default=None, sa_column=Column(Integer, primary_key=True, autoincrement=True))
    team_id: int = Field(sa_column=Column(Integer, ForeignKey("team.id", ondelete="CASCADE"), nullable=False))
    prompt_name: str = Field(sa_column=Column(Text, nullable=False))
    dataset_name: str = Field(sa_column=Column(Text, nullable=False))
    versions: list[int] = Field(sa_column=Column(JSONB, nullable=False))
    models: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    cases: list[dict[str, Any]] = Field(sa_column=Column(JSONB, nullable=False))
    status: str = Field(default="queued", sa_column=Column(Text, nullable=False))
    error: str = Field(default="", sa_column=Column(Text, nullable=False))
    created_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    )
    heartbeat_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    finished_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class EvalResult(SQLModel, table=True):
    """One case answered by one model with one prompt version."""

    __tablename__ = "eval_result"
    __table_args__ = (
        UniqueConstraint("run_id", "version", "model", "case_index", name="uq_eval_result_cell"),
    )

    id: int | None = Field(default=None, sa_column=Column(BigInteger, primary_key=True, autoincrement=True))
    run_id: int = Field(
        sa_column=Column(Integer, ForeignKey("eval_run.id", ondelete="CASCADE"), nullable=False)
    )
    version: int = Field(sa_column=Column(Integer, nullable=False))
    model: str = Field(sa_column=Column(Text, nullable=False))
    case_index: int = Field(sa_column=Column(Integer, nullable=False))
    passed: bool = Field(sa_column=Column(Boolean, nullable=False))
    output: str = Field(sa_column=Column(Text, nullable=False))
    error: str = Field(default="", sa_column=Column(Text, nullable=False))
    latency_ms: float = Field(sa_column=Column(Float, nullable=False))
    cost_micro_inr: int = Field(sa_column=Column(BigInteger, nullable=False))
