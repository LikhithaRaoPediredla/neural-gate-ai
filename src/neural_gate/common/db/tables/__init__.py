"""Importing this package registers every table with the SQLModel metadata."""

from neural_gate.common.db.tables.api_key import ApiKey
from neural_gate.common.db.tables.cache_entry import CacheEntry
from neural_gate.common.db.tables.evaluation import Dataset, EvalResult, EvalRun
from neural_gate.common.db.tables.prompt import Prompt, PromptVersion
from neural_gate.common.db.tables.refund import AgentOrder, AgentRefund
from neural_gate.common.db.tables.routing_policy import RoutingPolicy
from neural_gate.common.db.tables.team import Team
from neural_gate.common.db.tables.trace import Trace

__all__ = [
    "AgentOrder",
    "AgentRefund",
    "ApiKey",
    "CacheEntry",
    "Dataset",
    "EvalResult",
    "EvalRun",
    "Prompt",
    "PromptVersion",
    "RoutingPolicy",
    "Team",
    "Trace",
]
