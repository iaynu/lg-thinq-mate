import pytest
from pydantic import TypeAdapter, ValidationError

from schemas import (
    CONTRACT_VERSION,
    BridgeEvent,
    DeviceLogBatch,
    ErrorCode,
    Intent,
    PendingQuestion,
    UnderstandContext,
    WsEvent,
)

bridge = TypeAdapter(BridgeEvent)
ws = TypeAdapter(WsEvent)

ITINERARY = {
    "id": "it-1",
    "version": 2,
    "status": "confirmed",
    "stops": [],
    "condition_version": 1,
    "return_eta": "2026-12-10T18:00:00+09:00",
    "checks": [],
}

TIMED = [
    ({"name": "stt_final", "t_device": 1, "text": "안녕"}, "t_speech_end"),
    ({"name": "speech_start", "t_device": 1}, "t_speech_start"),
    ({"name": "tts_stopped", "t_device": 1, "turn_id": "t1"}, "t_stopped"),
]


def itinerary_updated(data):
    return {"type": "itinerary.updated", "session_id": "s1", "seq": 1, "data": data}


def batch(event):
    return {"batch_id": "b1", "session_id": "s1", "events": [event]}


def test_contract_version_and_error_code():
    assert CONTRACT_VERSION == "1.3.0-draft"
    assert ErrorCode.INVALID_STATE.value == "INVALID_STATE"


def test_itinerary_updated_valid():
    event = ws.validate_python(itinerary_updated({"trip_id": "tr-1", "itinerary": ITINERARY}))
    assert event.data.itinerary.version == 2
    assert event.contract_version == CONTRACT_VERSION


def test_itinerary_updated_without_version_rejected():
    itinerary = {k: v for k, v in ITINERARY.items() if k != "version"}
    with pytest.raises(ValidationError) as error:
        ws.validate_python(itinerary_updated({"trip_id": "tr-1", "itinerary": itinerary}))
    assert [e["loc"][-1] for e in error.value.errors()] == ["version"]


def test_itinerary_updated_empty_data_rejected():
    with pytest.raises(ValidationError):
        ws.validate_python(itinerary_updated({}))


@pytest.mark.parametrize("event,field", TIMED)
def test_bridge_time_field_required(event, field):
    bridge.validate_python(dict(event, **{field: 2}))
    DeviceLogBatch.model_validate(batch(dict(event, **{field: 2})))
    for validate, payload in (
        (bridge.validate_python, event),
        (DeviceLogBatch.model_validate, batch(event)),
    ):
        with pytest.raises(ValidationError) as error:
            validate(payload)
        assert [(e["type"], e["loc"][-1]) for e in error.value.errors()] == [("missing", field)]


def test_bridge_rejects_other_events_field():
    event = {"name": "tts_done", "t_device": 1, "turn_id": "t1", "t_stopped": 2}
    with pytest.raises(ValidationError):
        bridge.validate_python(event)
    with pytest.raises(ValidationError):
        DeviceLogBatch.model_validate(batch(event))


@pytest.mark.parametrize("name,extra", [("tts_done", {}), ("tts_stopped", {"t_stopped": 2})])
def test_tts_events_require_turn_id(name, extra):
    event = dict({"name": name, "t_device": 1}, **extra)
    with pytest.raises(ValidationError) as error:
        bridge.validate_python(event)
    assert [(e["type"], e["loc"][-1]) for e in error.value.errors()] == [("missing", "turn_id")]
    bridge.validate_python(dict(event, turn_id="t1"))


REPLY = {"template_id": "tpl-1", "text": "안내 문장"}
ERROR = {"code": "INTERNAL", "message": "실패"}


def turn_state(**data):
    return {"type": "turn.state", "session_id": "s1", "seq": 1, "data": {"turn_id": "t1", **data}}


@pytest.mark.parametrize(
    "data",
    [
        {"state": "speaking", "reply": REPLY},
        {"state": "failed", "error": ERROR},
        {"state": "processing"},
        {"state": "cancelled"},
    ],
)
def test_turn_state_valid(data):
    assert ws.validate_python(turn_state(**data)).data.state == data["state"]


@pytest.mark.parametrize(
    "data",
    [
        {"state": "speaking"},
        {"state": "speaking", "reply": None},
        {"state": "speaking", "error": ERROR},
        {"state": "failed"},
        {"state": "failed", "reply": REPLY},
        {"state": "processing", "reply": REPLY},
        {"state": "cancelled", "error": ERROR},
    ],
)
def test_turn_state_payload_mismatch_rejected(data):
    with pytest.raises(ValidationError):
        ws.validate_python(turn_state(**data))


def test_intent_source_default_and_values():
    assert Intent(type="recommend", confidence=1.0).source == "llm"  # 필드 없는 기존 값은 llm
    for source in ("rule", "llm", "fallback"):
        assert Intent(type="unknown", confidence=0.0, source=source).source == source
    with pytest.raises(ValidationError):
        Intent(type="unknown", confidence=0.0, source="regex")


def test_pending_question_proposal_id():
    assert PendingQuestion(question_id="q", kind="approve_proposal").proposal_id is None
    q = PendingQuestion(question_id="q", kind="approve_proposal", proposal_id="pr-1")
    assert q.proposal_id == "pr-1"


def test_understand_context_open_proposals_summary():
    ctx = UnderstandContext(
        session_id="s1",
        open_proposals=[{"id": "pr-1", "trigger": "rain", "reason": "비 예보"}],
    )
    [summary] = ctx.open_proposals
    assert (summary.id, summary.trigger, summary.reason) == ("pr-1", "rain", "비 예보")
    assert UnderstandContext(session_id="s1").open_proposals == []
    with pytest.raises(ValidationError):  # 1.2의 open_proposal_ids는 더 받지 않는다
        UnderstandContext(session_id="s1", open_proposal_ids=["pr-1"])
    with pytest.raises(ValidationError):  # 요약 항목은 trigger·reason이 필수
        UnderstandContext(session_id="s1", open_proposals=[{"id": "pr-1"}])
