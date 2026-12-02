"""Agent tools (SPEC §6.3). Identity never comes from the model (rule 1).

A tool receives a connection already inside the session's `tenant_transaction` and the
`Session`; no tool takes a tenant or contract id. A precondition that is not met raises
`ToolError` with a message the model can act on; the loop returns it as `is_error: true`
(rule 3). Definitions are strict (`strict: true`, no extra properties), because Sonnet/Opus 5.5
reject forced `tool_choice` (D8).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import psycopg

from agent.interface import Session


class ToolError(Exception):
    """A refused call; the message is shown to the model."""


Run = Callable[[psycopg.Connection, Session, dict], dict]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    properties: dict
    required: tuple[str, ...]
    run: Run

    def definition(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "strict": True,
            "input_schema": {
                "type": "object",
                "properties": self.properties,
                "required": list(self.required),
                "additionalProperties": False,
            },
        }


def registry() -> dict[str, Tool]:
    from agent.tools import contract, escalation, repairs, requests

    tools = [*contract.TOOLS, *escalation.TOOLS, *repairs.TOOLS, *requests.TOOLS]
    return {t.name: t for t in sorted(tools, key=lambda t: t.name)}  # stable order: cache
