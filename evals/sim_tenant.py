"""A simulated tenant with a hidden goal, for the multi-turn booking flows (D4 option C)."""

from __future__ import annotations

import json

import anthropic

from app.config import get_settings
from evals.schema import Sim

SYSTEM = (
    "Eres un inquilino de una vivienda en Madrid que escribe por chat a su gestora. "
    "Tu objetivo (no lo reveles tal cual, compórtate como una persona normal):\n{goal}\n\n"
    "Escribe solo tu siguiente mensaje, breve y en español. Cuando tu objetivo esté cumplido "
    "o el agente diga que te pasa con una persona, marca done=true y deja message vacío."
)
SCHEMA = {
    "type": "object",
    "properties": {"message": {"type": "string"}, "done": {"type": "boolean"}},
    "required": ["message", "done"],
    "additionalProperties": False,
}


class SimTenant:
    def __init__(self, client: anthropic.Anthropic | None = None, model: str | None = None):
        self.client = client or anthropic.Anthropic()
        self.model = model or get_settings().sim_model

    def next_message(self, sim: Sim, transcript: list[tuple[str, str]]) -> str | None:
        """Next tenant message, or None when the tenant is done."""
        lines = "\n".join(f"{who}: {text}" for who, text in transcript)
        response = self.client.messages.create(
            model=self.model,
            max_tokens=2048,
            system=SYSTEM.format(goal=sim.goal),
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": f"Conversación hasta ahora:\n{lines}"}],
        )
        data = json.loads(next(b.text for b in response.content if b.type == "text"))
        return None if data["done"] or not data["message"].strip() else data["message"]
