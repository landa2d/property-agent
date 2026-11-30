"""What the extraction model returns (structured output, D32).

The shape is kept small: structured outputs compile the schema into a grammar with a size limit,
and a typed object per field went over it. So every field has the same shape, its value is text
(a number, a date or a small JSON object, as the prompt says), and code validates it against the
domain model; a value that does not validate is rejected like a wrong quote.
Clauses are not copied by the model: it names each clause's heading and last words as printed,
and code cuts the clause text out of the PDF text, so a clause can never be paraphrased.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Status = Literal["stated", "not_stated", "ambiguous"]


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClauseOut(Out):
    kind: Literal["preamble", "clause", "annex"]
    heading: str = Field(description="The clause heading exactly as printed, e.g. '3. FIANZA'.")
    number: str = Field(
        description="The clause number as printed ('PRIMERA', 'IV', '3', 'Anexo 1'); "
        "'Preámbulo' for the opening part before the first clause."
    )
    title: str = Field(description="The clause title, as printed but in sentence case.")
    last_words: str = Field(
        description="The last 6 to 10 words of the clause body exactly as printed, "
        "ending with its final punctuation. Never signatures or the next heading."
    )
    supersedes: str = Field(
        description="For an annex: the number of the clause it modifies, as printed in that "
        "clause's heading. Empty otherwise."
    )


class TermOut(Out):
    status: Status
    clause: str = Field(
        description="The `number` of the clause that settles the field (the annex when an "
        "annex modifies it). Empty when not_stated."
    )
    quote: str = Field(
        description="The shortest span of that clause, copied exactly, that supports the value "
        "(or shows the ambiguity). Empty when not_stated."
    )
    value: str = Field(
        description="The value in the format the instructions give for this field. Empty "
        "unless stated."
    )


class TermsOut(Out):
    parties: TermOut
    property: TermOut
    start_date: TermOut
    end_date: TermOut
    rent_eur: TermOut
    payment_day: TermOut
    deposit_eur: TermOut
    extra_guarantee_eur: TermOut
    non_renewal_notice_days: TermOut
    pets: TermOut
    subletting_and_occupants: TermOut
    works_and_alterations: TermOut
    repair_responsibility: TermOut
    community_fees_and_ibi: TermOut


class ExtractionOut(Out):
    clauses: list[ClauseOut]
    terms: TermsOut
