"""Routing policy and the team context the gateway works with."""

from enum import StrEnum

from pydantic import BaseModel, Field

DEFAULT_ROUTE = "default"


class Strategy(StrEnum):
    CHEAPEST = "cheapest"
    FASTEST = "fastest"
    BEST_QUALITY = "best_quality"


class TeamContext(BaseModel):
    """Everything the gateway needs to know about the caller."""

    team_id: int
    team_name: str
    key_id: int
    rpm_limit: int | None = None
    budget_micro_inr: int | None = None
    token_budget: int | None = None
    blocked_topics: list[str] = Field(default_factory=list)
    routes: dict[str, Strategy] = Field(default_factory=dict)

    def strategy_for(self, route: str) -> Strategy:
        """Strategy of a named route, else the team default, else cheapest."""
        return self.routes.get(route) or self.routes.get(DEFAULT_ROUTE) or Strategy.CHEAPEST
