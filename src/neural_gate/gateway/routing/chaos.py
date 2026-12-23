"""The X-Tomato-Chaos test hook: treat named providers as failing for one request."""

from neural_gate.gateway.providers.base import ProviderError

CHAOS_HEADER = "x-tomato-chaos"
_DIRECTIVE = "fail-provider"


def parse_chaos_header(value: str | None) -> frozenset[str]:
    """Read ``fail-provider=<name>``; several directives may be separated by commas."""
    names = set()
    for part in (value or "").split(","):
        directive, _, name = part.strip().partition("=")
        if directive.strip().lower() == _DIRECTIVE and name.strip():
            names.add(name.strip().lower())
    return frozenset(names)


def raise_if_failing(provider: str, failing: frozenset[str]) -> None:
    if provider.lower() in failing:
        raise ProviderError(f"{provider} is failing (chaos test)", status=503)
