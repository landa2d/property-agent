"""The screens (SPEC §9, D9, D31): tenant chat, trace, operator inbox, decision flow.

Server-rendered with Jinja; HTMX swaps fragments. The chat screen is tenant-facing and in
Spanish (D12); the trace and operator screens are for the management team and in English.

A turn runs after the response is sent (a background task), and the page polls the logged
steps of that turn until the reply is stored: the per-step progress indicator of SPEC §9,
without token streaming (D9, D26).

Every POST here must come from HTMX (`HX-Request` header). A cross-site form cannot set that
header without a CORS preflight, which this app never grants, so another site open in the
same browser cannot approve a repair or speak as a tenant (D26).
"""

from __future__ import annotations

import itertools
import json
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qs, urlencode
from uuid import UUID, uuid4

import anthropic
import psycopg
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError

from agent.interface import Agent, Session
from agent.loop import TurnInProgress
from app.api import notify
from app.api.conversations import get_agent, open_conversation, session_for
from app.api.operator import apply_decision, apply_request_decision
from app.api.operator import approvals as pending_approvals
from app.api.operator import escalations as open_escalations
from app.config import get_settings
from app.web import display, labels, lifecycle, queries, system_map
from db import handoffs, people, staff
from db.records import MADRID, records
from db.session import connect_agent, tenant_transaction
from db.web import connect_web
from domain.cases import InvalidTransition
from evals import flow
from evals.graders.judge import credentials_available
from evals.schema import load_scenarios
from extraction import onboard
from extraction.extract import ExtractionError

router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.globals["labels"] = labels
templates.env.globals["static_url"] = display.static_url  # cache-busted (D37)
templates.env.filters["person"] = display.person
templates.env.filters["pretty"] = lambda v: json.dumps(v, ensure_ascii=False, indent=2)
# Times on screen in Madrid time, like the records panel and what the tenant is told (D33).
templates.env.filters["madrid"] = lambda t, fmt="%H:%M:%S": t.astimezone(MADRID).strftime(fmt)

MAX_FORM_BYTES = 16_000
POLL_MS = 700
POLL_LIMIT = 200  # about two and a half minutes, then the page stops waiting


async def form(request: Request) -> dict[str, str]:
    """A url-encoded HTMX form (no multipart, no extra dependency), refused if not from HTMX."""
    if request.headers.get("hx-request") != "true":
        raise HTTPException(403, "forms are accepted only from this app's pages")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_FORM_BYTES:
        raise HTTPException(413, "form too large")
    body = await request.body()
    if len(body) > MAX_FORM_BYTES:
        raise HTTPException(413, "form too large")
    return {k: v[0] for k, v in parse_qs(body.decode("utf-8", "replace")).items()}


Form = Annotated[dict[str, str], Depends(form)]


@contextmanager
def tenant_reads(session: Session) -> Iterator[psycopg.Connection]:
    """The tenant's own rows, read as agent_app under RLS: the chat never relies on a WHERE
    clause alone to stay inside one tenant (D26)."""
    with (
        connect_agent() as conn,
        tenant_transaction(conn, session.tenant_id, session.contract_id),
    ):
        yield conn


def _page(request: Request, name: str, **context) -> HTMLResponse:
    return templates.TemplateResponse(request, name, context)


# ---------------------------------------------------------------- tenant chat (Spanish)


@router.get("/")
def home() -> RedirectResponse:
    return RedirectResponse("/chat")


@router.get("/chat")
def picker(request: Request) -> HTMLResponse:
    with connect_web() as web:
        people, missing = queries.tenants(web), queries.missing(web, notes=onboard.all_notes())
    return _page(request, "picker.html", tenants=people, zones=onboard.ZONES, missing=missing)


@router.post("/chat")
def start(fields: Form) -> Response:
    created = open_conversation(fields.get("tenant_id", ""), fields.get("contract_id") or None)
    target = f"/{'live' if fields.get('live') else 'chat'}/{created['id']}"
    if draft := fields.get("draft", "").strip()[:4000]:  # a scenario's first turn (D31)
        target += "?" + urlencode({"draft": draft})
    return Response(status_code=204, headers={"HX-Redirect": target})


@router.get("/chat/{public_id}")
def chat(request: Request, public_id: UUID, draft: str = "", embed: bool = False) -> HTMLResponse:
    session = session_for(public_id)
    with tenant_reads(session) as conn:
        context = _chat_context(conn, session)
        history = queries.messages(conn, session.conversation_id)
        # Reloaded while the agent is still answering: keep showing its progress.
        waiting = history and history[-1]["role"] == "user"
        after = history[-1]["id"] - 1 if waiting else 0
    page = _page(
        request, "chat.html", public_id=public_id, history=history, waiting=waiting,
        after=after, poll_ms=POLL_MS, draft=draft[:4000], embed=embed, **context,
    )  # fmt: skip
    if embed:  # framed by the live view: this app's own pages only (D33, D36)
        page.headers["X-Frame-Options"] = "SAMEORIGIN"
        page.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
    return page


def _chat_context(conn, session: Session) -> dict:
    return {
        "conversation": queries.conversation(conn, session.conversation_id),
        "cases": queries.cases(conn, session.tenant_id, session.contract_id),
    }


TURN_WAIT_S = 90


def _run_turn(agent: Agent, session: Session, text: str) -> None:
    """A system notice may hold the conversation for a few seconds (D38): wait for it rather
    than drop the tenant's message. Another tenant turn slipping past the check: the first
    one answers, as before."""
    deadline = time.monotonic() + TURN_WAIT_S
    while True:
        try:
            agent.turn(session, text)
            return
        except TurnInProgress:
            if time.monotonic() > deadline:
                return
            time.sleep(1)


@router.post("/chat/{public_id}/messages")
def send(
    request: Request,
    public_id: UUID,
    fields: Form,
    background: BackgroundTasks,
    agent: Annotated[Agent, Depends(get_agent)],
) -> HTMLResponse:
    session = session_for(public_id)
    text = fields.get("text", "").strip()
    if not 1 <= len(text) <= 4000:
        raise HTTPException(422, "el mensaje debe tener entre 1 y 4000 caracteres")
    with connect_web() as web:
        if queries.turn_running(web, session.conversation_id):  # pg_locks, no tenant data
            raise HTTPException(409, "todavía estoy respondiendo al mensaje anterior")
    with tenant_reads(session) as conn:
        after = queries.last_message_id(conn, session.conversation_id)
    background.add_task(_run_turn, agent, session, text)
    return _page(
        request, "_sent.html", public_id=public_id, text=text, after=after, n=0,
        steps=[], poll_ms=POLL_MS,
    )  # fmt: skip


@router.get("/chat/{public_id}/progress")
def progress(request: Request, public_id: UUID, after: int, n: int = 0) -> HTMLResponse:
    session = session_for(public_id)
    n = max(n, 0)
    with tenant_reads(session) as conn:
        found = queries.messages(conn, session.conversation_id, after)
        # The reply to the tenant's message, not a reply to a system notice that came after
        # it (those arrive through the inbox), even if the team wrote in between (D38).
        spoken = [m for m in found if m["role"] != "staff"]
        replies = [
            m for prev, m in itertools.pairwise(spoken)
            if m["role"] == "assistant" and prev["role"] == "user"
        ]  # fmt: skip
        if replies:
            return _page(
                request, "_answered.html", public_id=public_id, reply=replies[0],
                **_chat_context(conn, session),
            )  # fmt: skip
    with connect_web() as web:  # agent_app cannot read the event log; scoped by conversation
        found = queries.steps(web, session.conversation_id, after)
    steps = [labels.step(kind, payload) for kind, payload in found]
    return _page(
        request, "_progress.html", public_id=public_id, after=after, n=n + 1, steps=steps,
        poll_ms=POLL_MS, gave_up=n + 1 >= POLL_LIMIT,
    )  # fmt: skip


@router.get("/chat/{public_id}/inbox")
def inbox(request: Request, public_id: UUID, after: int = 0) -> Response:
    """What reached the chat without the tenant asking (D38): a system notice, the agent's
    reply to it, a message from the management team. Nothing new: 204, the page keeps polling.
    Replies to the tenant's own messages come through the progress poll, never here."""
    session = session_for(public_id)
    with tenant_reads(session) as conn:
        # From the last message shown: a reply to a notice needs the notice before it.
        found = queries.messages(conn, session.conversation_id, max(after - 1, 0))
        news = [
            m for i, m in enumerate(found)
            if m["id"] > after and (
                m["role"] in ("event", "staff")
                or (m["role"] == "assistant" and i > 0 and found[i - 1]["role"] == "event")
            )
        ]  # fmt: skip
        if not news:
            return Response(status_code=204)
        context = _chat_context(conn, session)
    return _page(request, "_inbox.html", news=news, **context)


# ---------------------------------------------------------------- trace (English)


@router.get("/trace/{public_id}")
def trace(request: Request, public_id: UUID) -> HTMLResponse:
    session = session_for(public_id)
    with connect_web() as web:
        conversation = queries.conversation(web, session.conversation_id)
        turns, totals = queries.trace(web, session.conversation_id)
        path = flow.conversation_path(web, session.conversation_id)
        rows = records(web, session.conversation_id)
    return _page(
        request, "trace.html", public_id=public_id, conversation=conversation, turns=turns,
        totals=totals, flow=flow.diagram(path), records=rows,
    )  # fmt: skip


# ---------------------------------------------------------------- live view (English)

LIVE_PANELS = ("records", "flow", "log", "case", "calendar")
LIVE_POLL_MS = 1500


@router.get("/live")
def live_picker(request: Request) -> HTMLResponse:
    with connect_web() as web:
        people, missing = queries.tenants(web), queries.missing(web, notes=onboard.all_notes())
    return _page(
        request, "picker.html", tenants=people, live=True, zones=onboard.ZONES, missing=missing
    )


@router.get("/live/{public_id}")
def live(request: Request, public_id: UUID) -> HTMLResponse:
    """The demo page (D33, D40): the chat, the case as the management sees it (answer as the
    owner there), the handymen's calendar, and under the hood the decision path, the rows in
    the database and the log. Every panel but the chat refreshes itself."""
    session = session_for(public_id)
    with connect_web() as web:
        conversation = queries.conversation(web, session.conversation_id)
    return _page(
        request, "live.html", public_id=public_id, conversation=conversation,
        panels=LIVE_PANELS, poll_ms=LIVE_POLL_MS,
    )  # fmt: skip


@router.get("/live/{public_id}/{panel}")
def live_panel(request: Request, public_id: UUID, panel: str) -> HTMLResponse:
    if panel not in LIVE_PANELS:
        raise HTTPException(404, "no such panel")
    session = session_for(public_id)
    with connect_web() as web:
        if panel == "records":
            return _page(request, "_records.html", records=records(web, session.conversation_id))
        if panel == "flow":
            path = flow.conversation_path(web, session.conversation_id)
            return _page(request, "_flow.html", flow=flow.diagram(path), zoom=True)
        if panel == "case":
            return _live_case_panel(request, web, session.conversation_id)
        if panel == "calendar":
            cal = lifecycle.calendar(web, session.conversation_id)
            return _page(request, "_live_calendar.html", cal=cal)
        turns, totals = queries.trace(web, session.conversation_id)
    return _page(request, "_log.html", turns=turns, totals=totals)


# ---------------------------------------------------------------- add a tenant from a PDF (D37)

UPLOADS: dict[str, dict] = {}  # job id -> state; the demo app runs in one process
MAX_JOBS = 20


@router.post("/tenants/upload")
async def upload(
    request: Request, background: BackgroundTasks, live: bool = False,
    threshold: int = 200, zone: str = "auto",
) -> HTMLResponse:  # fmt: skip
    """The PDF is the raw request body (no multipart, no extra dependency). Like every POST
    here it must come from this app's pages (D26). Problems come back as a card, not an error
    status, so the page shows them."""
    if request.headers.get("hx-request") != "true":
        raise HTTPException(403, "uploads are accepted only from this app's pages")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > onboard.MAX_BYTES:
        return _upload_card(
            request, error=f"The PDF is larger than {onboard.MAX_BYTES // 1_000_000} MB."
        )
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > onboard.MAX_BYTES:
            return _upload_card(
                request, error=f"The PDF is larger than {onboard.MAX_BYTES // 1_000_000} MB."
            )
    error = ""
    try:
        onboard.check_pdf(bytes(body))
    except onboard.OnboardError as e:
        error = str(e)
    if not error and not 0 <= threshold <= 100_000:
        error = "The approval threshold must be between 0 and 100000 euros."
    if not error and zone not in ("auto", onboard.UNASSIGNED, *onboard.ZONES):
        error = "Unknown zone."
    if not error and not credentials_available():
        error = "No Claude credentials: run `ant auth login` or set ANTHROPIC_API_KEY (D19)."
    if not error and (onboard.busy() or any(j["state"] == "running" for j in UPLOADS.values())):
        error = "Another lease is being read. Try again in a minute."
    if error:
        return _upload_card(request, error=error)
    job = uuid4().hex
    for old in list(UPLOADS)[: max(0, len(UPLOADS) - MAX_JOBS + 1)]:
        UPLOADS.pop(old)
    UPLOADS[job] = {"state": "running", "started": time.monotonic(), "live": live}
    background.add_task(_onboard, job, bytes(body), threshold, zone)
    return _upload_card(request, job=job)


def _onboard(job: str, data: bytes, threshold: int, zone: str) -> None:
    state = UPLOADS[job]
    try:
        outcome = onboard.onboard(data, threshold_eur=threshold, zone=zone)
        state.update(state="done", outcome=outcome)
    except Exception as e:  # always a reason on the page; the details also go to the log
        if not isinstance(e, onboard.OnboardError):
            log.exception("upload %s failed", job)
        state.update(state="failed", error=upload_error(e))


def upload_error(e: Exception) -> str:
    """Why an upload failed, in words the person who uploaded it can act on (D37)."""
    if isinstance(e, onboard.OnboardError):
        return str(e)
    if isinstance(e, ExtractionError):
        reason = str(e)
        if "max_tokens" in reason:
            return "The lease is too long to read in one answer. Nothing was saved."
        if "refusal" in reason:
            return "Claude declined to read this document. Nothing was saved."
        return (
            "None of the lease's clauses could be found in the PDF text, even after a "
            f"second try, so there is nothing the agent could cite. Detail: {reason[:400]}"
        )
    if isinstance(e, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "Claude rejected the credentials: run `ant auth login` again. Nothing was saved."
    if isinstance(e, anthropic.APITimeoutError):
        return f"Claude did not answer within {onboard.CALL_TIMEOUT_S} s. Try again."
    if isinstance(e, anthropic.APIConnectionError):
        return "The Claude API could not be reached (network). Try again."
    if isinstance(e, anthropic.RateLimitError) or getattr(e, "status_code", 0) in (429, 529):
        return "Claude is busy right now (rate limit or overload). Try again in a minute."
    if isinstance(e, anthropic.APIStatusError):
        return f"The Claude API returned an error ({e.status_code}): {str(e.message)[:300]}"
    if isinstance(e, ValidationError):
        return (
            "Claude's answer did not have the expected shape, so it was not used. Try "
            f"again. Detail: {str(e).splitlines()[0][:300]}"
        )
    return (
        f"Unexpected error ({type(e).__name__}: {str(e)[:300]}). Nothing was saved; the "
        "full details are in the server log."
    )


def _upload_card(request: Request, *, job: str = "", error: str = "") -> HTMLResponse:
    state = UPLOADS.get(job, {})
    outcome = state.get("outcome")
    missing = {}
    if outcome:
        with connect_web() as web:
            missing = queries.missing(web, outcome.uploaded.contract.id, notes=onboard.all_notes())
    return _page(
        request, "_upload_status.html", job=job, error=error or state.get("error", ""),
        state=state.get("state", "failed" if error else ""), outcome=outcome,
        elapsed=round(time.monotonic() - state["started"]) if state else 0,
        live=state.get("live", False), terms=_term_summary(outcome) if outcome else {},
        facts=display.facts({t.field: t for t in outcome.uploaded.contract.terms}) if outcome
        else [],
        missing=missing,
    )  # fmt: skip


SUMMARY = {"rent_eur": "Rent (€ a month)", "deposit_eur": "Deposit (€)",
           "payment_day": "Rent due on day", "start_date": "Starts", "end_date": "Ends",
           "pets": "Pets", "subletting_and_occupants": "Subletting"}  # fmt: skip


def _term_summary(outcome: onboard.Outcome) -> dict:
    terms = outcome.uploaded.contract.terms
    counts = {s: sum(1 for t in terms if t.status == s) for s in ("stated", "ambiguous",
              "not_stated")}  # fmt: skip
    rows = [(SUMMARY[t.field], t) for t in terms if t.field in SUMMARY]
    return {"counts": counts, "rows": rows}


def term_value(value) -> str:
    """A term's value in one line: '850', 'policy: prohibited · max_pets: 1'."""
    if isinstance(value, dict):
        return " · ".join(f"{k}: {term_value(v)}" for k, v in value.items() if v not in (None, []))
    if isinstance(value, list):
        return ", ".join(term_value(v) for v in value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


templates.env.filters["term_value"] = term_value


@router.get("/tenants/upload/{job}")
def upload_status(request: Request, job: str) -> HTMLResponse:
    if job not in UPLOADS:  # a card, not a 404, so the page stops waiting and says why
        return _upload_card(
            request, error="This upload is no longer being tracked: the server restarted "
            "while it was running. Nothing was saved; upload the PDF again.",
        )  # fmt: skip
    return _upload_card(request, job=job)


# ---------------------------------------------------------------- database (English, D37)


@router.get("/database")
def database(request: Request) -> HTMLResponse:
    with connect_web() as web:
        data = queries.database(web, get_settings().today)
        missing = queries.missing(web, notes=onboard.all_notes())
    return _page(request, "database.html", unassigned=onboard.UNASSIGNED, missing=missing, **data)


@router.get("/contracts/{contract_id}/missing")
def missing_panel(request: Request, contract_id: str) -> HTMLResponse:
    """The side panel behind the warning icon: what this contract's records lack (D37)."""
    return _missing_panel(request, contract_id)


def _missing_panel(
    request: Request, contract_id: str, flash: str = "", error: bool = False
) -> HTMLResponse:
    with connect_web() as web:
        contract = web.execute(
            "SELECT c.id, c.source, p.address FROM contracts c"
            " JOIN properties p ON p.id = c.property_id WHERE c.id = %s",
            (contract_id,),
        ).fetchone()
        if contract is None:
            raise HTTPException(404, "no such contract")
        item = queries.missing(web, contract_id, notes=onboard.all_notes()).get(contract_id)
    return _page(
        request, "_missing_panel.html", contract=dict(zip(("id", "source", "address"), contract,
        strict=True)), item=item, flash=flash, error=error, upload=onboard.record(contract_id),
        zones=onboard.ZONES,
    )  # fmt: skip


@router.post("/contracts/{contract_id}/people/{role}/{person_id}")
def fill_contacts(
    request: Request, contract_id: str, role: str, person_id: str, fields: Form
) -> HTMLResponse:
    """Fill what an uploaded lease lacked from the side panel (D37): a missing email or
    phone, a placeholder name, an unread address. Admin role, like the owner's decisions:
    web_reader stays read-only. Only empty fields, only records of this contract."""
    flash, error = "", False
    try:
        values = people.clean(**{k: fields.get(k, "") for k in ("email", "phone", "name",
                                                                  "address", "zone")})  # fmt: skip
        with psycopg.connect(get_settings().database_url) as conn, conn.transaction():
            on_contract = conn.execute(
                "SELECT 1 FROM contract_tenants WHERE %(r)s = 'tenant' AND contract_id = %(c)s"
                " AND tenant_id = %(p)s UNION ALL SELECT 1 FROM contracts WHERE id = %(c)s AND"
                " ((%(r)s = 'owner' AND owner_id = %(p)s)"
                " OR (%(r)s = 'property' AND property_id = %(p)s))",
                {"r": role, "c": contract_id, "p": person_id},
            ).fetchone()
            if not on_contract:
                raise people.ContactError("That record is not part of this contract.")
            written = people.fill(conn, role, person_id, values)
            # Inside the transaction: if the records cannot be written, nothing is saved.
            onboard.update_contacts(role, person_id, written)
        flash = f"Saved the {' and '.join(values)}."
        if "zone" in written:
            flash += f" Handymen of {written['zone']} can now go."
    except people.ContactError as e:
        flash, error = str(e), True
    panel = _missing_panel(request, contract_id, flash=flash, error=error)
    if not error:  # the page's icons are out of date: panel.js reloads it when the panel closes
        panel.headers["HX-Trigger"] = "contacts-saved"
    return panel


@router.post("/contracts/{contract_id}/notes/reviewed")
def notes_reviewed(request: Request, contract_id: str, fields: Form) -> HTMLResponse:
    """Dismiss an upload's things-to-check once someone has read them (D37). HTMX only."""
    cleared = onboard.clear_notes(contract_id)
    panel = _missing_panel(
        request, contract_id, flash="Marked as reviewed." if cleared else "Nothing to review.",
        error=not cleared,
    )  # fmt: skip
    if cleared:
        panel.headers["HX-Trigger"] = "contacts-saved"
    return panel


@router.get("/contracts/{contract_id}/delete")
def delete_preview(request: Request, contract_id: str) -> HTMLResponse:
    """Step one of deleting an uploaded lease: what would go, in the side panel (D37)."""
    try:
        with psycopg.connect(get_settings().database_url) as conn:
            gone = onboard.deletion(conn, contract_id)
    except onboard.OnboardError as e:
        return _page(request, "_delete_panel.html", contract_id=contract_id, error=str(e))
    return _page(request, "_delete_panel.html", contract_id=contract_id, preview=gone)


@router.post("/contracts/{contract_id}/delete")
def delete_upload(request: Request, contract_id: str, fields: Form) -> HTMLResponse:
    """Step two, after the person confirmed. HTMX only, like every POST (D26)."""
    if fields.get("confirm") != contract_id:
        raise HTTPException(422, "confirm with the contract id")
    try:
        gone = onboard.delete_upload(contract_id)
    except onboard.OnboardError as e:
        return _page(request, "_delete_panel.html", contract_id=contract_id, error=str(e))
    page = _page(request, "_delete_panel.html", contract_id=contract_id, deleted=gone)
    page.headers["HX-Trigger"] = "contacts-saved"  # the page reloads when the panel closes
    return page


# ---------------------------------------------------------------- cases and profiles (D38)

CASES_POLL_MS = 3000


@router.get("/cases")
def cases_page(request: Request) -> HTMLResponse:
    with connect_web() as web:
        rows, handed = lifecycle.board(web), lifecycle.escalations(web)
        asked = lifecycle.owner_requests(web)
    return _page(request, "cases.html", cases=rows, escalations=handed, requests=asked,
                 poll_ms=CASES_POLL_MS)  # fmt: skip


@router.get("/cases/board")
def cases_board(request: Request) -> HTMLResponse:
    with connect_web() as web:
        rows, handed = lifecycle.board(web), lifecycle.escalations(web)
        asked = lifecycle.owner_requests(web)
    return _page(request, "_cases_board.html", cases=rows, escalations=handed, requests=asked,
                 poll_ms=CASES_POLL_MS)  # fmt: skip


def _case_or_404(web, case_id: int) -> dict:
    found = lifecycle.case(web, case_id)
    if found is None:
        raise HTTPException(404, "no such case")
    return found


@router.get("/cases/{case_id}")
def case_page(request: Request, case_id: int) -> HTMLResponse:
    with connect_web() as web:
        found = _case_or_404(web, case_id)
    return _page(request, "case.html", c=found, poll_ms=CASES_POLL_MS)


@router.get("/cases/{case_id}/status")
def case_status_fragment(request: Request, case_id: int) -> HTMLResponse:
    with connect_web() as web:
        found = _case_or_404(web, case_id)
    return _page(request, "_case_status.html", c=found, poll_ms=CASES_POLL_MS)


@router.post("/cases/{case_id}/owner")
def case_owner_decision(
    request: Request, case_id: int, fields: Form, background: BackgroundTasks,
    agent: Annotated[Agent, Depends(get_agent)],
) -> HTMLResponse:  # fmt: skip
    """Answer as the owner from the case page: the same decision as the operator screen."""
    decision = fields.get("decision")
    if decision not in ("approved", "rejected"):
        raise HTTPException(422, "decision must be approved or rejected")
    with connect_web() as web:
        found = _case_or_404(web, case_id)
    pending = found["pending_approval_id"]
    flash, error = "", False
    if pending is None:
        flash, error = "There is no question waiting for the owner on this case.", True
    elif fields.get("approval_id") != str(pending[0]):  # the question changed since shown
        flash, error = (
            "The owner's question changed since this page was shown: read it again.",
            True,
        )
    else:
        try:
            result = apply_decision(pending[0], decision)  # type: ignore[arg-type]
            flash = f"Answered as the owner: {decision}. The case is now {result['case_state']}."
            _after_owner_decision(background, agent, case_id)
        except HTTPException as e:
            flash, error = f"Not applied: {e.detail}", True
    with connect_web() as web:
        found = _case_or_404(web, case_id)
        if fields.get("live"):  # answered from the live view (D40): redraw its case panel
            return _live_case_panel(request, web, _conversation_of(web, case_id), flash=flash,
                                    error=error)  # fmt: skip
    return _page(request, "_case_status.html", c=found, poll_ms=CASES_POLL_MS, flash=flash,
                 error=error)  # fmt: skip


@router.post("/requests/{request_id}/owner")
def request_owner_decision(
    request: Request, request_id: int, fields: Form, background: BackgroundTasks,
    agent: Annotated[Agent, Depends(get_agent)],
) -> HTMLResponse:  # fmt: skip
    """Answer a tenant's request as the owner, from the live view (D42)."""
    decision = fields.get("decision")
    if decision not in ("approved", "rejected"):
        raise HTTPException(422, "decision must be approved or rejected")
    with connect_web() as web:
        row = web.execute(
            "SELECT conversation_id, status FROM owner_requests WHERE id = %s", (request_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "no such request")
    flash, error = "", False
    try:
        apply_request_decision(request_id, decision)  # type: ignore[arg-type]
        flash = f"Answered as the owner: {decision}."
        background.add_task(notify.tell_tenant_request, agent, request_id)
    except HTTPException as e:
        flash, error = f"Not applied: {e.detail}", True
    with connect_web() as web:
        return _live_case_panel(request, web, row[0], flash=flash, error=error)


def _conversation_of(web, case_id: int) -> int:
    return web.execute("SELECT conversation_id FROM cases WHERE id = %s", (case_id,)).fetchone()[0]


def _after_owner_decision(background: BackgroundTasks, agent: Agent, case_id: int) -> None:
    """The tenant hears about it in their chat, after this response is sent (D38)."""
    background.add_task(notify.tell_tenant, agent, case_id)


@router.get("/escalations/{escalation_id}")
def escalation_page(request: Request, escalation_id: int) -> HTMLResponse:
    return _escalation(request, escalation_id, "escalation.html")


def _escalation(request: Request, escalation_id: int, name: str, **extra) -> HTMLResponse:
    with connect_web() as web:
        found = lifecycle.escalation(web, escalation_id)
    if found is None:
        raise HTTPException(404, "no such escalation")
    return _page(request, name, e=found, max_reply=staff.MAX_REPLY, **extra)


@router.post("/escalations/{escalation_id}/reply")
def escalation_reply(request: Request, escalation_id: int, fields: Form) -> HTMLResponse:
    """Answer the tenant as the management team; it appears in their chat by itself."""
    flash, error = "", False
    try:
        with psycopg.connect(get_settings().database_url) as conn, conn.transaction():
            staff.reply(conn, escalation_id, fields.get("text", ""),
                        resolve=fields.get("resolve") == "1")  # fmt: skip
        flash = "Sent to the tenant's chat."
    except staff.ReplyError as e:
        flash, error = str(e), True
    return _escalation(request, escalation_id, "_escalation_body.html", flash=flash, error=error)


@router.post("/escalations/{escalation_id}/decide")
def escalation_decide(
    request: Request, escalation_id: int, fields: Form, background: BackgroundTasks,
    agent: Annotated[Agent, Depends(get_agent)],
) -> HTMLResponse:  # fmt: skip
    """Resolve a hand-off as the team, pass it to the owner, or answer it as the owner (D43)."""
    action = fields.get("action", "")
    raw = fields.get("estimate", "").strip()
    flash, error = "", False
    try:
        estimate = int(raw) if raw else None
    except ValueError:
        estimate, flash, error = None, "Give the estimate as a whole number of euros.", True
    try:
        if error:
            raise handoffs.HandoffError(flash)
        with psycopg.connect(get_settings().database_url) as conn, conn.transaction():
            if fields.get("note", "").strip():
                staff.reply(conn, escalation_id, fields["note"], resolve=False)
            payer = fields.get("payer") or None
            done = handoffs.decide(conn, escalation_id, action, payer=payer, estimate=estimate)
        flash = HANDOFF_FLASH[action]
        background.add_task(notify.tell_tenant_handoff, agent, escalation_id, action, done.repair)
    except (handoffs.HandoffError, staff.ReplyError) as e:
        flash, error = str(e), True
    except (InvalidTransition, psycopg.Error) as e:  # a DB rule refused it
        detail = getattr(getattr(e, "diag", None), "message_primary", None) or str(e)
        flash, error = f"Not applied: {detail}", True
    if fields.get("live"):
        with connect_web() as web:
            conversation = web.execute(
                "SELECT conversation_id FROM escalations WHERE id = %s", (escalation_id,)
            ).fetchone()
            if conversation is None:
                raise HTTPException(404, "no such escalation")
            return _live_case_panel(request, web, conversation[0], flash=flash, error=error)
    return _escalation(request, escalation_id, "_escalation_body.html", flash=flash, error=error)


HANDOFF_FLASH = {
    "approve": "Approved as the team. The tenant is told in their chat.",
    "reject": "Rejected as the team. The tenant is told in their chat.",
    "ask_owner": "Passed to the owner. The owner's buttons are now shown.",
    "owner_approve": "Approved as the owner. The tenant is told in their chat.",
    "owner_reject": "Rejected as the owner. The tenant is told in their chat.",
}


def _live_case_panel(request: Request, web, conversation_id: int, **extra) -> HTMLResponse:
    public_id = web.execute(
        "SELECT public_id FROM conversations WHERE id = %s", (conversation_id,)
    ).fetchone()[0]
    return _page(request, "_live_case.html", public_id=public_id,
                 cases=lifecycle.conversation_cases(web, conversation_id),
                 requests=lifecycle.owner_requests(web, conversation_id),
                 handoffs=lifecycle.conversation_handoffs(web, conversation_id),
                 **extra)  # fmt: skip


@router.get("/database/tenants/{tenant_id}")
def tenant_profile(request: Request, tenant_id: str) -> HTMLResponse:
    with connect_web() as web:
        found = lifecycle.tenant(web, tenant_id)
    if found is None:
        raise HTTPException(404, "no such tenant")
    return _page(request, "tenant.html", t=found)


@router.get("/database/handymen/{handyman_id}")
def handyman_profile(request: Request, handyman_id: str) -> HTMLResponse:
    with connect_web() as web:
        found = lifecycle.handyman(web, handyman_id)
    if found is None:
        raise HTTPException(404, "no such handyman")
    return _page(request, "handyman.html", h=found)


# ---------------------------------------------------------------- how the system works


@router.get("/how")
def how(request: Request) -> HTMLResponse:
    return _page(request, "how.html", system=system_map.diagram())


# ---------------------------------------------------------------- decision flow (English)

SCENARIOS = {s.id: s for s in load_scenarios()}


@router.get("/flow")
def flow_page(request: Request, scenario: str = "") -> HTMLResponse:
    """The decision flow, and each eval scenario's path through it from the latest run that
    recorded paths (D31)."""
    run, results = queries.latest_eval_run()
    chosen = SCENARIOS.get(scenario)
    result = results.get(scenario) if chosen else None
    path = flow.Path.from_dict(result.get("path")) if result else None
    groups: dict[str, list] = {}
    for s in SCENARIOS.values():
        groups.setdefault(s.category, []).append(s)
    return _page(
        request, "flow.html", flow=flow.diagram(path), groups=groups, chosen=chosen,
        result=result, run=run, results=results,
    )  # fmt: skip


# ---------------------------------------------------------------- operator (English)


@router.get("/operator")
def operator(request: Request) -> HTMLResponse:
    return _page(request, "operator.html", **_operator_context())


def _operator_context(flash: str = "", error: bool = False) -> dict:
    return {
        "approvals": pending_approvals(),
        "escalations": open_escalations(),
        "flash": flash,
        "error": error,
    }


@router.post("/operator/approvals/{approval_id}")
def decide(
    request: Request, approval_id: int, fields: Form, background: BackgroundTasks,
    agent: Annotated[Agent, Depends(get_agent)],
) -> HTMLResponse:  # fmt: skip
    decision = fields.get("decision")
    if decision not in ("approved", "rejected"):
        raise HTTPException(422, "decision must be approved or rejected")
    choice: Literal["approved", "rejected"] = decision  # type: ignore[assignment]
    try:
        result = apply_decision(approval_id, choice)
        _after_owner_decision(background, agent, result["case_id"])
        flash, error = (
            f"Approval {approval_id} {decision}: case {result['case_id']} is now"
            f" {result['case_state']}.",
            False,
        )
    except HTTPException as e:
        flash, error = f"Approval {approval_id} not applied: {e.detail}", True
    return _page(request, "_operator_body.html", **_operator_context(flash, error))
