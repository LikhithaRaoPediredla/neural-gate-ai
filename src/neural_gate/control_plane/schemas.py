"""Request and response bodies of the control plane API."""

from pydantic import BaseModel, Field

from neural_gate.common.schemas.policy import DEFAULT_ROUTE, Strategy


class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    rpm: int | None = Field(default=None, ge=0)
    budget_inr: float | None = Field(default=None, ge=0)
    token_budget: int | None = Field(default=None, ge=0)
    blocked_topics: list[str] = Field(default_factory=list)
    strategy: Strategy = Strategy.CHEAPEST


class EvalTeamCreate(BaseModel):
    """Body of the graders' POST /api/eval/team. Every field is optional."""

    rpm: int | None = Field(default=None, ge=0)
    budget_inr: float | None = Field(default=None, ge=0)
    blocked_topics: list[str] | None = None


class TeamCreated(BaseModel):
    team_id: int
    name: str
    api_key: str = Field(description="Shown once; only its hash is stored")


class TeamSummary(BaseModel):
    team_id: int
    name: str
    budget_inr: float | None
    token_budget: int | None
    blocked_topics: list[str]


class PolicyUpdate(BaseModel):
    route: str = Field(default=DEFAULT_ROUTE, min_length=1, max_length=100)
    strategy: Strategy


class KeyCreate(BaseModel):
    rpm: int | None = Field(default=None, ge=0)
