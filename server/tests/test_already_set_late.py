"""같은 귀가 시각을 다시 말했을 때 "이미 그렇게 되어 있어요"가 틀린 경우(발표 12/22 오답).

원장 return_by가 이미 그 값이라 조건은 바뀌지 않는다(effective_change). 그래도 지금 코스(걸린 초안·열린 변경안·확정 일정)의
귀가 예정(M5 return_eta)이 그 시각을 넘으면 "이미 그렇게 되어 있어요" 대신 두 시각을 함께 말한다. 상태는 아무것도
바꾸지 않는다(버전·변경안·확정본 그대로). 코스가 시각 안이거나 코스가 없으면 지금처럼 "이미 그렇게 되어 있어요"다.
실제 LLM·외부 호출은 없다.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import main
from app.pipeline import ALREADY_SET, ALREADY_SET_LATE, _course_runs_late
from nlu import render
from test_destination_voice import Voice
from test_mvp_flow import itinerary_version, open_proposals
from test_script_align import WOLJEONGGYO, YEOMION, script_server  # noqa: F401  (fixture)

KST = timezone(timedelta(hours=9))


def to_draft(http, return_said):
    """말로 준비 질문 3개(귀가 시각 = return_said) → 화면에서 월정교·여미온 코스 미리보기(첫 초안이 열린다)."""
    voice = Voice(http)
    voice.say("여행 모드 시작해")
    voice.trip_id = main.core.get_session(voice.session).active_trip_id
    voice.say("친구와 함께 갈래")
    voice.say("문화와 산책을 즐기고 싶어")
    assert voice.say(return_said).template_id == "rec.theme"
    listed = voice.post("/v1/trips/%s/recommend" % voice.trip_id, base_version=voice.ledger()["version"])
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    return voice, voice.draft([ids[WOLJEONGGYO], ids[YEOMION]], listed["list_version"])


def eta_of(course):
    return datetime.fromisoformat(course["return_eta"]).strftime("%H:%M")


# --- 파이프라인(대본 서버: 초안 귀가 15:37) ----------------------------------------------------------------


@pytest.mark.pipeline
def test_same_return_time_with_a_late_draft_says_the_course_runs_late(script_server):
    """재현: 귀가 14:00이 이미 원장에 있고 초안 귀가가 15:37인데 같은 시각을 다시 말했다. 고치기 전에는 ack.already_set."""
    voice, draft = to_draft(script_server, "오후 2시까지 돌아올래")
    assert eta_of(draft["proposed"]) == "15:37"
    before = voice.ledger()["version"]
    reply = voice.say("2시 전에 돌아오게 바꿔줘", proposal_id=draft["id"])
    assert reply.template_id == ALREADY_SET_LATE
    assert reply.text == ("돌아오는 시각은 이미 오후 2시까지로 되어 있어요. "
                          "그런데 지금 코스는 오후 3시 37분에 돌아와서 그 시각을 넘어요.")
    assert voice.ledger()["version"] == before  # 아무것도 바꾸지 않는다
    assert voice.proposal_status(draft["id"]) == "open" and itinerary_version(voice) == 0


@pytest.mark.pipeline
@pytest.mark.parametrize("said", ["6시 전에 돌아오게 바꿔줘", "오후 6시까지 돌아올래"])
def test_same_return_time_with_a_course_in_time_is_still_already_set(script_server, said):
    """귀가 18:00, 초안 귀가 15:37(시각 안): 지금처럼 "이미 그렇게 되어 있어요"."""
    voice, draft = to_draft(script_server, "오후 6시까지 돌아올래")
    before = voice.ledger()["version"]
    reply = voice.say(said, proposal_id=draft["id"])
    assert (reply.template_id, reply.text) == (ALREADY_SET, "이미 그렇게 되어 있어요.")
    assert voice.ledger()["version"] == before and voice.proposal_status(draft["id"]) == "open"


@pytest.mark.pipeline
def test_same_return_time_with_a_late_confirmed_course_says_so(script_server):
    """확정 일정의 귀가가 조건을 넘을 때도 같다(확정본·버전 그대로)."""
    voice, draft = to_draft(script_server, "오후 2시까지 돌아올래")
    confirmed = voice.approve(draft)  # 화면에서 확정(귀가 검사 violated 그대로 확정된다)
    assert eta_of(confirmed) == "15:37" and itinerary_version(voice) == 1 and not open_proposals(voice)
    before = voice.ledger()["version"]
    reply = voice.say("2시 전에 돌아오게 바꿔줘")
    assert reply.template_id == ALREADY_SET_LATE
    assert reply.text == ("돌아오는 시각은 이미 오후 2시까지로 되어 있어요. "
                          "그런데 지금 코스는 오후 3시 37분에 돌아와서 그 시각을 넘어요.")
    assert voice.ledger()["version"] == before and itinerary_version(voice) == 1


@pytest.mark.pipeline
def test_same_return_time_said_twice_answers_the_same_both_times(script_server):
    voice, draft = to_draft(script_server, "오후 2시까지 돌아올래")
    first = voice.say("2시 전에 돌아오게 바꿔줘", proposal_id=draft["id"])
    second = voice.say("2시 전에 돌아오게 바꿔줘", proposal_id=draft["id"])
    assert first.template_id == second.template_id == ALREADY_SET_LATE and first.text == second.text
    assert voice.proposal_status(draft["id"]) == "open"


# --- 판정 단위(YJ 재현 시각: 원장 21:00, 코스 귀가 21:36) -------------------------------------------------------


def cond(value, due_at):
    return SimpleNamespace(key="return_by", value=value, due_at=due_at)


def course(eta, state="met"):
    return SimpleNamespace(return_eta=eta, checks=[SimpleNamespace(key="return_by", state=state)])


def ctx(conditions, proposals=(), itinerary=None, pending=None):
    ledger = SimpleNamespace(conditions=list(conditions))
    return SimpleNamespace(basis=SimpleNamespace(ledger=ledger), open_proposals=list(proposals),
                           itinerary=itinerary, pending_question=pending)


NINE = datetime(2026, 12, 22, 21, 0, tzinfo=KST)
LATE = datetime(2026, 12, 22, 21, 36, tzinfo=KST)
EARLY = datetime(2026, 12, 22, 20, 40, tzinfo=KST)


def test_yj_case_confirmed_course_back_at_2136_with_return_by_2100():
    plan = _course_runs_late(ctx([cond("21:00", NINE)], itinerary=course(LATE)), {"return_by"})
    assert plan.template_id == ALREADY_SET_LATE
    assert render(plan.template_id, plan.values) == (
        "돌아오는 시각은 이미 오후 9시까지로 되어 있어요. 그런데 지금 코스는 오후 9시 36분에 돌아와서 그 시각을 넘어요.")


def test_course_back_in_time_or_exactly_on_time_keeps_already_set():
    assert _course_runs_late(ctx([cond("21:00", NINE)], itinerary=course(EARLY)), {"return_by"}) is None
    assert _course_runs_late(ctx([cond("21:00", NINE)], itinerary=course(NINE)), {"return_by"}) is None


def test_no_course_keeps_already_set():
    assert _course_runs_late(ctx([cond("21:00", NINE)]), {"return_by"}) is None


def test_other_keys_said_again_keep_already_set():
    """귀가 시각을 말하지 않았으면(분위기 같은 값 등) 코스 귀가를 꺼내지 않는다."""
    assert _course_runs_late(ctx([cond("21:00", NINE)], itinerary=course(LATE)), {"mood"}) is None


def test_no_return_time_or_not_a_clock_value_keeps_already_set():
    assert _course_runs_late(ctx([], itinerary=course(LATE)), {"return_by"}) is None
    assert _course_runs_late(ctx([cond("unlimited", None)], itinerary=course(LATE)), {"return_by"}) is None


def test_without_due_at_the_course_check_decides():
    """due_at이 없는 옛 원장: 그 코스의 귀가 검사가 violated일 때만."""
    assert _course_runs_late(ctx([cond("21:00", None)], itinerary=course(LATE, "violated")), {"return_by"}) is not None
    assert _course_runs_late(ctx([cond("21:00", None)], itinerary=course(LATE, "met")), {"return_by"}) is None


def test_the_asked_draft_comes_before_other_open_drafts_and_the_confirmed_course():
    asked = SimpleNamespace(id="p1", proposed=course(EARLY))
    other = SimpleNamespace(id="p2", proposed=course(LATE))
    question = SimpleNamespace(proposal_id="p1")
    assert _course_runs_late(ctx([cond("21:00", NINE)], [asked, other], course(LATE), question), {"return_by"}) is None
    late = _course_runs_late(ctx([cond("21:00", NINE)], [other, asked], course(EARLY)), {"return_by"})
    assert late is None  # 걸린 질문이 없으면 가장 나중에 열린 변경안(asked, 시각 안)
    assert _course_runs_late(ctx([cond("21:00", NINE)], [asked, other], course(EARLY)), {"return_by"}) is not None


def test_the_template_is_registered():
    from app.pipeline import TEMPLATE_IDS
    assert ALREADY_SET_LATE in TEMPLATE_IDS
