"""Domain models: the single source of truth for seeds, extraction output and DB shape (D3).

Two layers:
- Reference data (owners, tenants, properties, handymen, repair catalogue) and contract seeds,
  as authored in `data/seeds/`.
- The resolved contract (clauses with text, terms with status/clause/quote), produced
  deterministically from a seed by `data/generator` and loaded into the DB. Extraction
  (Phase 7) produces the same `ResolvedContract` shape, so the two can be compared field by field.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Id = Annotated[str, Field(pattern=r"^[a-z]+_[a-z0-9_]+$")]
Money = Annotated[int, Field(ge=0)]
WordingPath = Annotated[str, Field(pattern=r"^[a-z_]+(/[a-z_]+)?/[a-z0-9]+$")]  # kind[/variant]/id


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------- enums


class TermStatus(StrEnum):
    stated = "stated"
    not_stated = "not_stated"
    ambiguous = "ambiguous"


class Party(StrEnum):
    owner = "owner"
    tenant = "tenant"


class FaultCause(StrEnum):
    """Classified by the model in Phase 5; mapped to a payer by code."""

    daily_wear = "daily_wear"
    age = "age"
    misuse = "misuse"
    common_element = "common_element"
    unclear = "unclear"


class Skill(StrEnum):
    plumbing = "plumbing"
    heating = "heating"
    electrical = "electrical"
    carpentry = "carpentry"
    appliances = "appliances"
    locksmith = "locksmith"
    general = "general"  # odd jobs that are not repairs


class Weekday(StrEnum):
    mon = "mon"
    tue = "tue"
    wed = "wed"
    thu = "thu"
    fri = "fri"
    sat = "sat"


# --------------------------------------------------------------------------- reference data


class Owner(Strict):
    id: Id
    name: str
    email: str
    phone: str
    proxy_name: str | None = None


class Tenant(Strict):
    id: Id
    name: str
    email: str
    phone: str


class Property(Strict):
    id: Id
    address: str
    zone: str
    owner_id: Id
    # From the management agreement, not the lease (D2).
    approval_threshold_eur: Money


class WeeklySlot(Strict):
    weekday: Weekday
    start: dt.time
    end: dt.time
    booked: bool = False

    @model_validator(mode="after")
    def _ordered(self) -> WeeklySlot:
        if self.end <= self.start:
            raise ValueError("slot end must be after start")
        return self


class Handyman(Strict):
    id: Id
    name: str
    phone: str
    skills: list[Skill] = Field(min_length=1)
    zones: list[str] = Field(min_length=1)
    weekly_slots: list[WeeklySlot]


class RepairCatalogItem(Strict):
    category: Annotated[str, Field(pattern=r"^[a-z][a-z_]*$")]
    description: str
    required_skill: Skill
    typical_cost_eur: Money | None = None
    paid_by_tenant: bool = False  # a paid service, not a repair: the contract does not apply
    # An appliance of the flat not on the list: no price; the owner arranges it (D34).
    owner_arranges: bool = False

    @model_validator(mode="after")
    def _priced_unless_owner_arranges(self) -> RepairCatalogItem:
        if (self.typical_cost_eur is None) != self.owner_arranges:
            raise ValueError(f"{self.category}: a typical cost unless the owner arranges it")
        if self.owner_arranges and self.paid_by_tenant:
            raise ValueError(f"{self.category}: owner-arranged is not a paid service")
        return self


class Calendar(Strict):
    """Weekly slot patterns are materialised for `weeks` weeks from `anchor_monday`."""

    anchor_monday: dt.date
    weeks: int = Field(ge=1, le=8)

    @model_validator(mode="after")
    def _monday(self) -> Calendar:
        if self.anchor_monday.weekday() != 0:
            raise ValueError("anchor_monday must be a Monday")
        return self


# --------------------------------------------------------------------------- term values

# Fields whose value is a scalar.
SCALAR_FIELDS = (
    "start_date",
    "end_date",
    "rent_eur",
    "payment_day",
    "deposit_eur",
    "extra_guarantee_eur",
    "non_renewal_notice_days",
)


class Parties(Strict):
    owner: str
    owner_representative: str | None
    tenants: list[str] = Field(min_length=1)


class PropertyTerm(Strict):
    address: str


class Pets(Strict):
    policy: Literal["prohibited", "allowed", "owner_written_consent"]
    max_pets: int | None = None
    species: list[str] | None = None


class SublettingAndOccupants(Strict):
    subletting: Literal["prohibited", "owner_written_consent"]
    max_occupants: int | None = None
    residential_use_only: bool = True
    short_term_lets: Literal["prohibited"] = "prohibited"


class WorksAndAlterations(Strict):
    minor_works_without_consent: bool
    allowed_without_consent: list[str] = []
    expressly_prohibited: list[str] = []
    other_works: Literal["owner_written_consent"] = "owner_written_consent"


class RepairResponsibility(Strict):
    default_payer: Party = Party.owner
    tenant_pays_daily_wear: bool
    tenant_small_repair_cap_eur: Money | None = None
    tenant_pays_misuse: bool = True
    common_elements: Literal["owner_manages_with_community"] = "owner_manages_with_community"


class CommunityFeesAndIbi(Strict):
    community_fees: Party
    ibi: Party


class Terms(Strict):
    """Ground-truth values of a contract. `None` means the field is not stated."""

    start_date: dt.date | None = None
    end_date: dt.date | None = None
    rent_eur: Money | None = None
    payment_day: Annotated[int, Field(ge=1, le=28)] | None = None
    deposit_eur: Money | None = None
    extra_guarantee_eur: Money | None = None
    non_renewal_notice_days: Annotated[int, Field(ge=1)] | None = None
    pets: Pets | None = None
    subletting_and_occupants: SublettingAndOccupants | None = None
    works_and_alterations: WorksAndAlterations | None = None
    repair_responsibility: RepairResponsibility | None = None
    community_fees_and_ibi: CommunityFeesAndIbi | None = None


FIELDS = (
    "parties",
    "property",
    *SCALAR_FIELDS,
    "pets",
    "subletting_and_occupants",
    "works_and_alterations",
    "repair_responsibility",
    "community_fees_and_ibi",
)


# --------------------------------------------------------------------------- contract seed


Numbering = Literal["arabic", "ordinal", "roman", "clause"]


class ClauseRef(Strict):
    """One clause of a seed: which library wording renders it, in document order."""

    wording: WordingPath


class Annex(Strict):
    """An annex overrides the main clause of the same kind for the fields it marks.

    `previous` holds the values the superseded clause still shows (e.g. the old rent).
    """

    wording: WordingPath
    signed: dt.date
    previous: dict[str, object] = {}


class ContractSeed(Strict):
    id: Id
    property_id: Id
    owner_id: Id
    tenant_ids: list[Id] = Field(min_length=1)
    signed: dt.date
    numbering: Numbering
    terms: Terms
    # Fields whose clause is deliberately ambiguous; their value in `terms` must be None.
    ambiguous: list[str] = []
    clauses: list[ClauseRef] = Field(min_length=1)
    annexes: list[Annex] = []

    @model_validator(mode="after")
    def _ambiguous_have_no_value(self) -> ContractSeed:
        for field in self.ambiguous:
            if field not in Terms.model_fields:
                raise ValueError(f"unknown ambiguous field {field!r}")
            if getattr(self.terms, field) is not None:
                raise ValueError(f"ambiguous field {field!r} must have no value")
        return self


# --------------------------------------------------------------------------- resolved contract


class Clause(Strict):
    id: Id
    number: str
    title: str
    text: str
    page: int | None = None
    supersedes_clause_id: Id | None = None


class ContractTerm(Strict):
    field: str
    value: object | None
    status: TermStatus
    clause_id: Id | None
    quote: str | None

    @model_validator(mode="after")
    def _status_shape(self) -> ContractTerm:
        if self.status == TermStatus.not_stated:
            if self.value is not None or self.clause_id or self.quote:
                raise ValueError(f"{self.field}: not_stated term carries no value, clause or quote")
        else:
            if not (self.clause_id and self.quote):
                raise ValueError(f"{self.field}: {self.status} term needs clause_id and quote")
            if self.status == TermStatus.ambiguous and self.value is not None:
                raise ValueError(f"{self.field}: ambiguous term carries no value")
        return self


class ResolvedContract(Strict):
    id: Id
    property_id: Id
    owner_id: Id
    tenant_ids: list[Id]
    clauses: list[Clause]
    terms: list[ContractTerm]

    @model_validator(mode="after")
    def _consistent(self) -> ResolvedContract:
        by_id = {c.id: c for c in self.clauses}
        if [t.field for t in self.terms] != list(FIELDS):
            raise ValueError("terms must list every field once, in FIELDS order")
        for t in self.terms:
            if t.clause_id is None:
                continue
            clause = by_id.get(t.clause_id)
            if clause is None:
                raise ValueError(f"{t.field}: unknown clause {t.clause_id}")
            if t.quote not in clause.text:  # rule 5: quotes are verbatim
                raise ValueError(f"{t.field}: quote is not a substring of {t.clause_id}")
        return self

    def term(self, field: str) -> ContractTerm:
        return next(t for t in self.terms if t.field == field)


class UploadedContract(Strict):
    """A lease added from the screens (D37): the PDF's extraction, and the owner, property and
    tenants made from its parties. Kept as JSON next to the PDF so a reseed loads it again."""

    owner: Owner
    property: Property
    tenants: list[Tenant] = Field(min_length=1)
    contract: ResolvedContract
    pdf: str  # file name inside the uploads directory
    cost_usd: float
    uploaded_at: dt.datetime
    # What to check by hand: unread parts, placeholders to fill in.
    notes: list[str] = Field(default_factory=list)
    # People of the lease who were already in the database and were linked, not created.
    linked: list[str] = Field(default_factory=list)
