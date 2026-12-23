"""Database errors raised by repositories."""


class TeamNotFoundError(Exception):
    """Raised when a team does not exist."""


class TeamNameConflictError(Exception):
    """Raised when a team name is already taken."""
