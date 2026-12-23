"""Request and response bodies of the control plane API."""

from typing import Any, Literal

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


class TeamUpdate(BaseModel):
    """Only the fields that are sent change; null removes a limit."""

    budget_inr: float | None = Field(default=None, ge=0)
    token_budget: int | None = Field(default=None, ge=0)
    blocked_topics: list[str] = Field(default_factory=list)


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
    routes: dict[str, str] = Field(default_factory=dict)


class PolicyUpdate(BaseModel):
    route: str = Field(default=DEFAULT_ROUTE, min_length=1, max_length=100)
    strategy: Strategy


class KeyCreate(BaseModel):
    rpm: int | None = Field(default=None, ge=0)


class PromptMessage(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, description="Text with optional {{ variable }} placeholders")


class PromptCreate(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
    messages: list[PromptMessage] = Field(min_length=1)


class PromptPromote(BaseModel):
    version: int = Field(ge=1)


class PromptVersionView(BaseModel):
    version: int
    messages: list[dict[str, str]]
    variables: list[str]


class PromptSummary(BaseModel):
    name: str
    live_version: int
    versions: list[PromptVersionView]


class DatasetCase(BaseModel):
    """``check`` compares the answer with ``expected``; ``judge`` asks a model if they agree."""

    variables: dict[str, str] = Field(default_factory=dict)
    input: str = Field(default="", description="Sent as the user message after the prompt")
    expected: str = Field(min_length=1)
    check: Literal["contains", "exact", "json", "judge"] = "contains"


class DatasetCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    cases: list[DatasetCase] = Field(min_length=1, max_length=200)


class EvalRunCreate(BaseModel):
    prompt: str
    dataset: str
    versions: list[int] = Field(min_length=1, max_length=5)
    models: list[str] = Field(min_length=1, max_length=5)


class EvalComparison(BaseModel):
    version: int
    model: str
    cases: int
    errors: int
    accuracy: float
    median_latency_ms: float | None
    cost_inr: float


class EvalRunView(BaseModel):
    run_id: int
    prompt: str
    dataset: str
    status: str
    error: str
    completed: int
    total: int
    comparison: list[EvalComparison]


class EvalRunDetail(EvalRunView):
    cases: list[dict[str, Any]]
    results: list[dict[str, Any]]
