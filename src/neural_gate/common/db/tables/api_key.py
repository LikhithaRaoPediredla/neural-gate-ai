"""A team's API key. Only the SHA-256 hash is stored."""

from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, Text, func
from sqlmodel import Field, SQLModel


class ApiKey(SQLModel, table=True):
    __tablename__ = "api_key"

    id: int | None = Field(default=None, sa_column=Column(Integer, primary_key=True, autoincrement=True))
    team_id: int = Field(
        sa_column=Column(Integer, ForeignKey("team.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    key_hash: str = Field(sa_column=Column(Text, nullable=False, unique=True))
    key_prefix: str = Field(sa_column=Column(Text, nullable=False), description="Shown in the admin UI")
    rpm_limit: int | None = Field(default=None, sa_column=Column(Integer))
    revoked_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    created_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    )
