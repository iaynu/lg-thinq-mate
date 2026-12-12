"""다른 포트의 개발 서버에서 띄운 화면이 부를 수 있어야 한다."""

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app.main import app
from app.metrics import store

client = TestClient(app)
ORIGIN = "http://localhost:5173"


def preflight(origin):
    return client.options("/v1/turns", headers={
        "Origin": origin, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    })


@pytest.mark.parametrize("origin", [ORIGIN, "http://127.0.0.1:3000", "http://localhost"])
def test_preflight_from_localhost(origin):
    store.clear()
    response = preflight(origin)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "content-type" in response.headers["access-control-allow-headers"].lower()
    assert store.all() == []  # 사전 요청은 API 호출로 세지 않는다


@pytest.mark.parametrize("origin", ["http://example.com", "http://localhost.example.com"])
def test_other_origins_are_not_allowed(origin):
    assert "access-control-allow-origin" not in preflight(origin).headers


@pytest.mark.parametrize("path,status", [("/v1/memory", 200), ("/v1/nope", 404)])
def test_contract_version_header_is_exposed(path, status):
    response = client.get(path, headers={"Origin": ORIGIN})
    assert response.status_code == status
    assert response.headers["access-control-allow-origin"] == ORIGIN
    assert response.headers["access-control-expose-headers"] == "contract_version"
    assert response.headers["contract_version"] == s.CONTRACT_VERSION


def test_cors_origins_from_env(monkeypatch):
    from app.main import cors_origins

    monkeypatch.delenv("CORS_ALLOW_ORIGINS", raising=False)
    assert cors_origins() == []
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", " https://a.example.com/ ,https://b.example.com,, ")
    assert cors_origins() == ["https://a.example.com", "https://b.example.com"]
