"""Answers the semantic cache can reuse."""

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlmodel import Field, SQLModel


class CacheEntry(SQLModel, table=True):
    """``scope_hash`` covers everything except the last user message, so contexts never mix."""

    __tablename__ = "cache_entry"
    __table_args__ = (
        UniqueConstraint("team_id", "scope_hash", "prompt_hash", name="uq_cache_entry_prompt"),
        Index("ix_cache_entry_team_id_expires_at", "team_id", "expires_at"),
    )

    id: int | None = Field(default=None, sa_column=Column(BigInteger, primary_key=True, autoincrement=True))
    team_id: int = Field(sa_column=Column(Integer, ForeignKey("team.id", ondelete="CASCADE"), nullable=False))
    scope_hash: str = Field(sa_column=Column(Text, nullable=False))
    prompt_hash: str = Field(sa_column=Column(Text, nullable=False))
    prompt: str = Field(sa_column=Column(Text, nullable=False))
    embedding: Any = Field(default=None, sa_column=Column(Vector(384)))
    answer: str = Field(sa_column=Column(Text, nullable=False))
    provider: str = Field(sa_column=Column(Text, nullable=False))
    model: str = Field(sa_column=Column(Text, nullable=False))
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
