"""계약 1.5.2: 서버 STT 주소와 칸(SttResult, TurnCreate.stt_id, TurnReply.speech_id, SttFinalEvent.stt_id),
응답 소리 주소(GET /v1/speech/{speech_id}, 선언만). 모두 추가라 옛 화면(1.5.1)은 그대로 동작한다.
"""

import json
from pathlib import Path
from typing import get_args

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import schemas as s
from app.events import bus
from app.main import app, state
from app.metrics import store

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[2]
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "  # 내용은 읽지 않는다(구현 전)
OLD_TURN = {"id": "t-old", "session_id": "s152", "request_id": "r-old", "input_mode": "voice",
            "text": "추천해 줘", "barge_in": False}


@pytest.fixture(autouse=True)
def clean():
    state.clear()
    bus.clear()
    store.clear()


# --- 칸 ---------------------------------------------------------------------------


def test_version():
    assert s.CONTRACT_VERSION >= "1.5.2-draft"  # 1.5.3부터는 test_contract_153


def test_stt_result_shape():
    assert get_args(s.SttStatus) == ("ok", "noisy", "empty", "failed")
    assert get_args(s.SttErrorCode) == ("STT_NOISY", "STT_EMPTY", "STT_USE_TOUCH", "STT_FAILED")
    ok = s.SttResult(status="ok", text="성심당 들렀다 가자", stt_id="stt-1")
    assert ok.error_code is None and ok.say is None
    with pytest.raises(ValidationError):
        s.SttResult(status="ok", text="x")  # stt_id는 서버가 늘 만든다
    with pytest.raises(ValidationError):
        s.SttResult(status="failed", stt_id="stt-1", error_code="STT_OTHER")  # 닫힌 목록
    with pytest.raises(ValidationError):
        s.SttResult(status="maybe", stt_id="stt-1")


def test_turn_create_stt_id_only_with_voice():
    assert s.TurnCreate.model_validate({**OLD_TURN, "stt_id": "stt-1"}).stt_id == "stt-1"
    for mode in ("touch", "text"):
        with pytest.raises(ValidationError):
            s.TurnCreate.model_validate({**OLD_TURN, "input_mode": mode, "stt_id": "stt-1"})
    response = client.post("/v1/turns", json={**OLD_TURN, "input_mode": "text", "stt_id": "stt-1"})
    assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"


def test_reply_speech_id_and_bridge_stt_id_are_optional():
    assert s.TurnReply(template_id="x", text="안녕").speech_id is None
    assert s.TurnReply.model_validate({"template_id": "x", "text": "안녕", "speech_id": "sp-1"}).speech_id == "sp-1"
    old = s.SttFinalEvent.model_validate({"name": "stt_final", "t_device": 1, "text": "응", "t_speech_end": 1})
    assert old.stt_id is None
    new = s.SttFinalEvent.model_validate({"name": "stt_final", "t_device": 1, "text": "응", "t_speech_end": 1,
                                          "stt_id": "stt-1"})
    assert new.stt_id == "stt-1"
    old_error = s.BridgeErrorEvent.model_validate({"name": "error", "t_device": 1, "error_code": "MIC_DENIED"})
    assert old_error.say is None
    stt_error = s.BridgeErrorEvent.model_validate({"name": "error", "t_device": 1, "error_code": "STT_EMPTY",
                                                   "say": "다시 말씀해 주세요"})
    assert stt_error.say == "다시 말씀해 주세요"


# --- 옛 화면 호환(서버 먼저 배포) -------------------------------------------------


def test_old_client_turn_without_stt_id_still_works():
    response = client.post("/v1/turns", json=OLD_TURN)
    assert response.status_code == 202 and response.json()["state"] == "processing"


def test_new_turn_with_stt_id_is_accepted_and_runs_like_before():
    response = client.post("/v1/turns", json={**OLD_TURN, "id": "t-new", "request_id": "r-new", "stt_id": "stt-x"})
    assert response.status_code == 202  # 모르는 stt_id여도 text로 예전처럼 처리한다


def test_old_client_device_logs_and_eval_turn_unchanged():
    logs = {"batch_id": "b152", "session_id": "s152", "events": [
        {"name": "stt_final", "t_device": 1, "text": "응", "t_speech_end": 1}]}
    assert client.post("/v1/metrics/device-logs", json=logs).status_code == 200
    result = client.post("/v1/eval/text-turn", json={"request_id": "r-eval", "session_id": "s152", "text": "추천해 줘"})
    assert result.status_code == 200
    reply = result.json()["reply"]
    assert reply is not None and reply.get("speech_id") is None  # 서버는 아직 채우지 않는다


# --- 새 주소 ----------------------------------------------------------------------


def test_stt_before_implementation_is_failed_with_touch_guidance():
    response = client.post("/v1/sessions/s152/stt", content=WAV, headers={"Content-Type": "audio/wav"})
    assert response.status_code == 200
    body = s.SttResult.model_validate(response.json())
    assert (body.status, body.error_code, body.text) == ("failed", "STT_FAILED", None)
    assert body.say and "화면" in body.say and body.stt_id.startswith("stt-")
    assert [e for e in store.all() if e.type == "turn_completed"] == []  # 턴을 만들지 않는다


def test_speech_is_declared_but_not_found_yet():
    response = client.get("/v1/speech/sp-1")
    assert response.status_code == 404
    assert s.ErrorResponse.model_validate(response.json()).code == s.ErrorCode.NOT_FOUND


def test_openapi_declares_both_routes():
    paths = client.get("/openapi.json").json()["paths"]
    stt = paths["/v1/sessions/{session_id}/stt"]["post"]
    assert list(stt["requestBody"]["content"]) == ["audio/wav"]
    assert stt["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/SttResult")
    speech = paths["/v1/speech/{speech_id}"]["get"]
    assert list(speech["responses"]["200"]["content"]) == ["audio/mpeg"] and "404" in speech["responses"]


def test_generated_contracts_have_new_fields():
    types = (ROOT / "contracts" / "types.ts").read_text(encoding="utf-8")
    assert "stt_id?:" in types and "speech_id?:" in types
    assert '"STT_NOISY" | "STT_EMPTY" | "STT_USE_TOUCH" | "STT_FAILED"' in types
    openapi = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    assert "SttResult" in openapi["components"]["schemas"]
    bridge = (ROOT / "contracts" / "bridge.d.ts").read_text(encoding="utf-8")
    for word in ("stt_url", "speech_url", "stt_id", "say?:", "STT_NOISY", "STT_EMPTY", "STT_USE_TOUCH", "STT_FAILED"):
        assert word in bridge, word
    assert "push_to_talk" not in bridge and "session_id?:" not in bridge.split("ListenOptions")[1].split("}")[0]
