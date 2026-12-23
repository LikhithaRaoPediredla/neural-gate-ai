"""Importing this package registers every table with the SQLModel metadata."""

from neural_gate.common.db.tables.api_key import ApiKey
from neural_gate.common.db.tables.routing_policy import RoutingPolicy
from neural_gate.common.db.tables.team import Team
from neural_gate.common.db.tables.trace import Trace

__all__ = ["ApiKey", "RoutingPolicy", "Team", "Trace"]
