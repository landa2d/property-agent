"""What every agent implementation offers the API and the eval harness."""

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Session:
    """Bound server-side; never supplied by the model (rule 1)."""

    tenant_id: str
    contract_id: str
    conversation_id: int


@dataclass(frozen=True)
class Reply:
    text: str
    # Clauses the reply relies on. The eval grades citations on this list, not on the text.
    cited_clause_ids: list[str] = field(default_factory=list)


class Agent(Protocol):
    name: str
    model: str

    def turn(self, session: Session, text: str) -> Reply:
        """Handle one tenant message: store it, act, store and return the reply."""
        ...

    def notify(self, session: Session, notice: str) -> Reply:
        """Tell the tenant about a change outside the conversation (D38): store the system
        notice, act, store and return the reply."""
        ...
