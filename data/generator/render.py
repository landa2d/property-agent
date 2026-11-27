"""ResolvedContract -> HTML -> PDF (WeasyPrint). Same input gives byte-identical output."""

import os
from pathlib import Path

import jinja2

from data.generator.resolve import Resolution
from data.seeds import Reference
from domain.models import Clause, ResolvedContract

TEMPLATES = Path(__file__).resolve().parent / "templates"


def _heading(style: str):
    def heading(c: Clause) -> str:
        if c.id.endswith("_00"):  # preamble
            return c.title.upper()
        return {
            "arabic": f"{c.number}. {c.title.upper()}",
            "ordinal": f"{c.number}.- {c.title}",
            "roman": f"{c.number}. {c.title}",
            "clause": f"Cláusula {c.number} — {c.title}",
        }[style]

    return heading


def render_html(res: Resolution, ref: Reference) -> str:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(TEMPLATES),
        autoescape=True,
        undefined=jinja2.StrictUndefined,
    )
    contract = res.contract
    return env.get_template("contract.html.j2").render(
        contract=contract,
        body=[c for c in contract.clauses if c.supersedes_clause_id is None],
        annexes=[c for c in contract.clauses if c.supersedes_clause_id is not None],
        owner=ref.owners[contract.owner_id],
        tenants=[ref.tenants[t] for t in contract.tenant_ids],
        heading=_heading(res.seed.numbering),
    )


def render_pdf(res: Resolution, ref: Reference) -> tuple[bytes, ResolvedContract]:
    """Return the PDF bytes and the contract with each clause's page number filled in."""
    # fontTools stamps "now" into each embedded font subset unless SOURCE_DATE_EPOCH is set,
    # which made renders a second apart differ byte for byte.
    os.environ.setdefault("SOURCE_DATE_EPOCH", "0")
    import weasyprint  # imported lazily: needs system libraries (pango)

    document = weasyprint.HTML(string=render_html(res, ref)).render()
    page_of = {anchor: i for i, page in enumerate(document.pages, 1) for anchor in page.anchors}
    clauses = [c.model_copy(update={"page": page_of[c.id]}) for c in res.contract.clauses]
    return document.write_pdf(), res.contract.model_copy(update={"clauses": clauses})
