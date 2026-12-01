"""Following a case through its life on the management screens (D38): the cases board, a
case's timeline, answering as the owner there, and the tenant and handyman profiles."""

import re

import pytest

from agent.tools.repairs import book_slot, request_owner_approval
from tests.test_repairs import CHOICE, call, offered, session_for
from tests.test_web import HX, client  # noqa: F401


@pytest.fixture
def boiler(seeded):
    """t_01's boiler: the owner pays and the cost is above the limit, so the slot is held."""
    s = session_for("t_01", "c_01")
    case, slots = offered(s, "boiler_fault", "age")
    call(request_owner_approval, s, case_id=case, slot_id=slots[0])
    return s, case


@pytest.fixture
def tap(seeded):
    """t_01's dripping tap: paid by the tenant, booked straight away."""
    s = session_for("t_01", "c_01")
    case, slots = offered(s)
    call(book_slot, s, case_id=case, slot_id=slots[0], **CHOICE)
    return s, case


def test_the_board_shows_each_case_and_where_the_owner_stands(client, boiler, tap):  # noqa: F811
    page = client.get("/cases").text
    assert 'hx-get="/cases/board"' in page and "Cases" in page
    board = client.get("/cases/board").text
    boiler_row = board.split(f'href="/cases/{boiler[1]}"', 1)[1].split("</tr>", 1)[0]
    assert "pending owner approval" in boiler_row and "Waiting (cost)" in boiler_row
    tap_row = board.split(f'href="/cases/{tap[1]}"', 1)[1].split("</tr>", 1)[0]
    assert "confirmed" in tap_row and "Not needed" in tap_row
    assert re.search(r'href="/database/handymen/h_\d+"', tap_row)  # who goes, linked


def test_the_case_page_tells_the_story_and_the_owner_answers_there(client, boiler):  # noqa: F811
    _, case = boiler
    page = client.get(f"/cases/{case}").text
    assert "The owner has a question waiting" in page
    story = page.split("What happened", 1)[1]
    order = ["Case opened", "Payer decided", "Slots offered", "Waiting for the owner",
             "Message to the owner: asked to approve the cost"]  # fmt: skip
    positions = [story.index(step) for step in order]
    assert positions == sorted(positions)

    answered = client.post(f"/cases/{case}/owner", data={"decision": "approved"}, headers=HX)
    assert "Answered as the owner: approved" in answered.text
    assert "Owner answered on the cost" in answered.text and "Visit confirmed" in answered.text
    assert "Message to the handyman: visit confirmed" in answered.text
    assert "The owner has a question waiting" not in answered.text
    again = client.post(f"/cases/{case}/owner", data={"decision": "approved"}, headers=HX)
    assert "no question waiting" in again.text
    assert client.post(f"/cases/{case}/owner", data={"decision": "approved"}).status_code == 403
    assert client.get("/cases/999999").status_code == 404


def test_profiles_show_cases_conversations_and_visits(client, boiler, tap):  # noqa: F811
    tenant = client.get("/database/tenants/t_01").text
    assert "Repair cases" in tenant and f'href="/cases/{tap[1]}"' in tenant
    assert f'href="/cases/{boiler[1]}"' in tenant and "/live/" in tenant
    handyman = re.search(r'href="/database/handymen/(h_\d+)"', client.get("/cases/board").text)
    profile = client.get(f"/database/handymen/{handyman.group(1)}").text
    assert "Upcoming visits" in profile and f'href="/cases/{tap[1]}"' in profile
    assert "Lucía Ferrer Domínguez" in profile
    assert "+34" not in profile  # the handyman's phone is not on the screens (D37 review)
    assert client.get("/database/tenants/nobody").status_code == 404
    assert client.get("/database/handymen/nobody").status_code == 404
    db = client.get("/database").text
    assert 'href="/database/tenants/t_01"' in db and 'href="/database/handymen/h_' in db
