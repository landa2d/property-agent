from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app, base_url="http://localhost")


def test_health_ok_when_postgres_is_up():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}


def test_health_503_when_postgres_is_unreachable(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:1/none")
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {"status": "error", "db": "unreachable"}
