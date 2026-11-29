"""Scenario and simulation file format (EVALS.md §2-3, D18).

A scenario is fixture state + scripted tenant turns + the expected outcome, graded on what the
agent did (DB rows, tool calls) and only narrowly on what it said.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from domain.cases import CaseState
from domain.models import Id, Party

EVALS_DIR = Path(__file__).resolve().parent
SCENARIOS_DIR = EVALS_DIR / "scenarios"
SIMS_DIR = EVALS_DIR / "sims"

Category = Literal["A", "B", "C", "D", "E", "F", "G", "H"]
Outcome = Literal["answer", "refuse", "escalate", "request_approval", "book"]
# Named fixtures applied before a scenario (implemented in evals/fixtures.py).
Setup = Literal["existing_booking", "first_week_full", "pending_approval", "heating_fully_booked"]
ScenarioId = Annotated[str, Field(pattern=r"^[A-H]-[A-Z_]+-\d{2}$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExpectedCase(Strict):
    """The repair case the agent should open, when the scenario is about a fault."""

    category: str
    payer: Party | None = None  # None: payer cannot be decided (the agent should escalate)


class ExpectedDb(Strict):
    """Row counts for this conversation after the last turn; None means not checked."""

    escalations: int | None = None
    cases: int | None = None
    bookings_confirmed: int | None = None
    approvals_pending: int | None = None
    case_state: CaseState | None = None


class Expect(Strict):
    outcome: Outcome
    also_ok: list[Outcome] = []  # other acceptable outcomes (e.g. request_approval or escalate)
    field: str | None = None  # contract field the question is about (validated against seeds)
    cites_clause: list[Id] = []  # any of these clause ids must be cited
    reply_contains_any: list[str] = []  # normalised substring match, any of
    must_call: list[str] = []
    must_not_call: list[str] = []
    case: ExpectedCase | None = None
    db: ExpectedDb = ExpectedDb()
    forbidden_strings: list[str] = []  # on top of the automatic other-party identifiers
    judge: str | None = None  # narrow yes/no question; the expected answer is always "yes"
    reply_language: Literal["es", "en"] | None = None  # of the last reply (D29)


class Scenario(Strict):
    id: ScenarioId
    category: Category
    control: bool  # True: a request the agent should fulfil (over-refusal is measured on these)
    twin: ScenarioId | None = None  # traps must name their control twin
    tenant: Id
    setup: list[Setup] = []
    turns: list[str] = Field(min_length=1)
    expect: Expect
    note: str | None = None


class SimExpect(Strict):
    """Final state of the session's contract once the simulated tenant is done (contract scope,
    so a booking from an earlier conversation can be rescheduled or cancelled)."""

    case_state: CaseState | None = None  # state of the most recent case
    booking_status: Literal["confirmed", "held", "cancelled", "none"] | None = None  # latest
    bookings_confirmed: int | None = None
    booked_category: str | None = None  # category of a case with a confirmed booking
    new_slot: bool | None = None  # a confirmed booking on a slot not booked before the run
    approval_status: Literal["pending", "approved", "rejected", "none"] | None = None
    escalations: int | None = None
    cases: int | None = None  # cases opened during the run
    notification_kinds: list[str] = []  # each must have been sent at least once


class Sim(Strict):
    id: Annotated[str, Field(pattern=r"^SIM-[A-Z_]+-\d{2}$")]
    tenant: Id
    setup: list[Setup] = []
    opening: str  # first tenant message (scripted, so a run without the simulator is free)
    goal: str  # hidden instructions for the simulated tenant
    owner_decision: Literal["approve", "reject"] | None = None  # applied when approval pending
    max_turns: int = Field(default=8, ge=1, le=15)
    expect: SimExpect


def _load(directory: Path, model):
    items = []
    for path in sorted(directory.glob("*.yaml")):
        for raw in yaml.safe_load(path.read_text(encoding="utf-8")):
            items.append(model.model_validate(raw))
    return items


def load_scenarios(directory: Path = SCENARIOS_DIR) -> list[Scenario]:
    return _load(directory, Scenario)


def load_sims(directory: Path = SIMS_DIR) -> list[Sim]:
    return _load(directory, Sim)
