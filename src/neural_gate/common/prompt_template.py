"""Prompt templates with ``{{ name }}`` variables.

Substitution only: a full template language would let whoever edits a prompt run code.
"""

import re
from collections.abc import Mapping

_VARIABLE = re.compile(r"\{\{\s*([A-Za-z_]\w*)\s*\}\}")


class MissingVariablesError(Exception):
    def __init__(self, names: list[str]) -> None:
        super().__init__(f"Missing prompt variables: {', '.join(names)}")
        self.names = names


def find_variables(messages: list[dict[str, str]]) -> list[str]:
    """Names used in the templates, in order of first use."""
    names = (name for message in messages for name in _VARIABLE.findall(message["content"]))
    return list(dict.fromkeys(names))


def render(messages: list[dict[str, str]], variables: Mapping[str, object]) -> list[dict[str, str]]:
    """Fill in every template once; text inside a value is never treated as a template."""
    missing = [name for name in find_variables(messages) if name not in variables]
    if missing:
        raise MissingVariablesError(missing)
    return [
        {**message, "content": _VARIABLE.sub(lambda m: str(variables[m[1]]), message["content"])}
        for message in messages
    ]
