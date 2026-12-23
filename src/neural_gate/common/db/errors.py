"""Database errors raised by repositories and services."""


class NotFoundError(Exception):
    """Something the request refers to does not exist."""


class ConflictError(Exception):
    """The request clashes with what is already stored."""


class TeamNotFoundError(NotFoundError):
    """Raised when a team does not exist."""


class TeamNameConflictError(ConflictError):
    """Raised when a team name is already taken."""
