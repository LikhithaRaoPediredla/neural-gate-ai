"""How one named route of a team chooses a model."""

from sqlalchemy import Column, ForeignKey, Integer, Text, UniqueConstraint
from sqlmodel import Field, SQLModel


class RoutingPolicy(SQLModel, table=True):
    __tablename__ = "routing_policy"
    __table_args__ = (UniqueConstraint("team_id", "route", name="uq_routing_policy_team_route"),)

    id: int | None = Field(default=None, sa_column=Column(Integer, primary_key=True, autoincrement=True))
    team_id: int = Field(sa_column=Column(Integer, ForeignKey("team.id", ondelete="CASCADE"), nullable=False))
    route: str = Field(sa_column=Column(Text, nullable=False), description="'default' or a custom route name")
    strategy: str = Field(sa_column=Column(Text, nullable=False))
