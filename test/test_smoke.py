"""Smoke tests: the app boots, serves the UI, and does not leak secrets."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_index_serves_html():
    response = client.get("/")
    assert response.status_code == 200
    assert "期货" in response.text


def test_meta_has_expected_shape_and_no_full_api_key():
    response = client.get("/api/meta")
    assert response.status_code == 200
    data = response.json()
    assert "instruments" in data
    assert "settings" in data
    llm = data["settings"]["llm"]
    # the API key itself must never be exposed; only has_key / key_hint
    assert "api_key" not in llm
    assert "has_key" in llm


def test_health_endpoint():
    response = client.get("/api/health")
    assert response.status_code == 200


def test_ingest_requires_token():
    response = client.post("/api/ingest", json={"text": "测试消息"})
    assert response.status_code == 403
