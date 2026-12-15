import asyncio
import json
from email import policy
from email.parser import BytesParser

import httpx
import pytest

from app.config import Settings
from app.main import MAX_OFFER_BYTES, create_app
from app.realtime import CALLS_URL

OFFER = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
ANSWER = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=recvonly\r\n"
HEADERS = {"Content-Type": "application/sdp"}
DEMO_KEY = "test-token-not-a-credential"


def request(app, *calls):
    async def run():
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            return [await client.request(method, path, **options) for method, path, options in calls]

    return asyncio.run(run())


def test_health_and_session_without_key():
    def no_upstream_call(_request):
        pytest.fail("OpenAI request sent without credentials")

    app = create_app(
        Settings(_env_file=None, openai_api_key=" "),
        transport=httpx.MockTransport(no_upstream_call),
    )
    status, session = request(
        app,
        ("GET", "/api/health", {}),
        ("POST", "/api/realtime/session", {"content": OFFER, "headers": HEADERS}),
    )

    assert status.status_code == 200
    assert status.json()["api_key_configured"] is False
    assert status.headers["cache-control"] == "no-store"
    assert session.status_code == 503
    assert "OPENAI_API_KEY" in session.json()["detail"]


def test_sdp_exchange_uses_ga_multipart_and_keeps_key_server_side():
    def upstream(request):
        assert request.method == "POST"
        assert str(request.url) == CALLS_URL
        assert request.headers["Authorization"] == f"Bearer {DEMO_KEY}"
        assert "OpenAI-Beta" not in request.headers
        multipart = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode() + request.content
        )
        parts = {part.get_param("name", header="content-disposition"): part for part in multipart.iter_parts()}
        assert parts["sdp"].get_payload(decode=True).decode() == OFFER
        config = json.loads(parts["session"].get_payload(decode=True))
        assert config["type"] == "realtime"
        assert config["model"] == "gpt-realtime-2.1-mini"
        assert config["audio"]["input"]["transcription"]["language"] == "ko"
        assert config["audio"]["input"]["turn_detection"]["create_response"] is True
        assert config["output_modalities"] == ["audio"]
        return httpx.Response(201, text=ANSWER)

    app = create_app(Settings(_env_file=None, openai_api_key=DEMO_KEY), transport=httpx.MockTransport(upstream))
    health, response = request(
        app,
        ("GET", "/api/health", {}),
        ("POST", "/api/realtime/session", {"content": OFFER, "headers": HEADERS}),
    )

    assert health.json()["api_key_configured"] is True
    assert DEMO_KEY not in health.text
    assert response.status_code == 201
    assert response.text == ANSWER
    assert response.headers["content-type"] == "application/sdp"
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(("content_type", "payload", "status"), [
    ("text/plain", OFFER, 415),
    ("application/sdp", b"\xff", 400),
    ("application/sdp", "v=0\nm=video 9 UDP/TLS/RTP/SAVPF 111\n", 400),
    ("application/sdp", "x" * (MAX_OFFER_BYTES + 1), 413),
])
def test_rejects_invalid_offers(content_type, payload, status):
    def no_upstream_call(_request):
        pytest.fail("Invalid input reached the upstream provider")

    app = create_app(
        Settings(_env_file=None, openai_api_key=DEMO_KEY),
        transport=httpx.MockTransport(no_upstream_call),
    )
    (response,) = request(
        app, ("POST", "/api/realtime/session", {"content": payload, "headers": {"Content-Type": content_type}})
    )
    assert response.status_code == status


@pytest.mark.parametrize(("upstream_status", "status"), [(401, 502), (429, 429), (500, 502), (201, 502)])
def test_reports_upstream_error_without_forwarding_body(upstream_status, status):
    def upstream(_request):
        return httpx.Response(upstream_status, text="internal upstream details")

    app = create_app(
        Settings(_env_file=None, openai_api_key=DEMO_KEY),
        transport=httpx.MockTransport(upstream),
    )
    (response,) = request(app, ("POST", "/api/realtime/session", {"content": OFFER, "headers": HEADERS}))
    assert response.status_code == status
    assert "internal upstream details" not in response.text


def test_reports_upstream_timeout():
    def upstream(request):
        raise httpx.ReadTimeout("OpenAI timed out", request=request)

    app = create_app(
        Settings(_env_file=None, openai_api_key=DEMO_KEY),
        transport=httpx.MockTransport(upstream),
    )
    (response,) = request(app, ("POST", "/api/realtime/session", {"content": OFFER, "headers": HEADERS}))
    assert response.status_code == 504
