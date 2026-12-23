"""The refund agent's demonstration orders and the refunds it created. Money is in paise."""

from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime, ForeignKey, Integer, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel


class AgentOrder(SQLModel, table=True):
    """``items`` holds one entry per line: name, quantity and the paise paid for the line."""

    __tablename__ = "agent_order"

    id: str = Field(sa_column=Column(Text, primary_key=True))
    customer: str = Field(sa_column=Column(Text, nullable=False))
    restaurant: str = Field(sa_column=Column(Text, nullable=False))
    items: list[dict[str, Any]] = Field(sa_column=Column(JSONB, nullable=False))
    status: str = Field(sa_column=Column(Text, nullable=False))
    closed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True)),
        description="When it was delivered or cancelled",
    )


class AgentRefund(SQLModel, table=True):
    """``order_id`` is unique, so the database itself rules out a second refund."""

    __tablename__ = "agent_refund"

    id: int | None = Field(default=None, sa_column=Column(Integer, primary_key=True, autoincrement=True))
    order_id: str = Field(
        sa_column=Column(Text, ForeignKey("agent_order.id", ondelete="CASCADE"), nullable=False, unique=True)
    )
    items: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    amount_paise: int = Field(sa_column=Column(Integer, nullable=False))
    reason: str = Field(sa_column=Column(Text, nullable=False))
    status: str = Field(sa_column=Column(Text, nullable=False))
    session_id: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    )
