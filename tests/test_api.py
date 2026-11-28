"""JSON API (SPEC §9), with the stub agent: no API calls."""

import pytest
from fastapi.testclient import TestClient

from agent.loop import TurnInProgress
from agent.stub import STUB_REPLY, StubAgent
from app.api.conversations import get_agent
from app.main import app


@pytest.fixture
def client(seeded):
    app.dependency_overrides[get_agent] = StubAgent
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_conversation_message_and_trace(client):
    created = client.post("/api/conversations", json={"tenant_id": "t_01"})
    assert created.status_code == 201
    body = created.json()
    assert body["contract_id"] == "c_01"
    reply = client.post(f"/api/conversations/{body['id']}/messages", json={"text": "Hola"})
    assert reply.status_code == 200 and reply.json()["reply"] == STUB_REPLY
    trace = client.get(f"/api/conversations/{body['id']}/trace").json()
    assert [e["kind"] for e in trace["events"]] == ["tool_call"]


def test_unknown_tenant_contract_or_conversation(client):
    assert client.post("/api/conversations", json={"tenant_id": "t_99"}).status_code == 404
    wrong = {"tenant_id": "t_01", "contract_id": "c_02"}  # not t_01's contract
    assert client.post("/api/conversations", json=wrong).status_code == 404
    assert client.post("/api/conversations/999999/messages", json={"text": "x"}).status_code == 404
    assert client.get("/api/conversations/999999/trace").status_code == 404


def test_empty_message_rejected(client):
    conv = client.post("/api/conversations", json={"tenant_id": "t_01"}).json()["id"]
    assert client.post(f"/api/conversations/{conv}/messages", json={"text": ""}).status_code == 422


def test_busy_conversation_is_409(client):
    class Busy:
        name = model = "busy"

        def turn(self, session, text):
            raise TurnInProgress("still answering the previous message")

    app.dependency_overrides[get_agent] = Busy
    conv = client.post("/api/conversations", json={"tenant_id": "t_01"}).json()["id"]
    assert client.post(f"/api/conversations/{conv}/messages", json={"text": "x"}).status_code == 409
