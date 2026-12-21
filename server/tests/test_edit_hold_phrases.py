"""규칙 놓침 3단계(말 범위 측정 2026-12-21): 경유지 더하기·순서 바꾸기·빠른 순서·나중에(보류)·되돌리기 말투.
실제 LLM·서버 기동 없음(가짜 엔진 fixture로 코스 초안을 만든다, tests/test_server_revise.py와 같은 방법).

- 경유지 더하기: 이름 없는 말("한 곳 더 넣어 줘")은 경유 후보의 첫 곳, 이름을 말하면("황리단길도 넣어 줘") 그 이름을 경유
  후보에서 찾는다(못 찾으면 고치지 않는다). 이름 말은 열린 코스 초안이 있고 다른 질문이 걸려 있지 않으며 다른 규칙이 모두
  맞지 않을 때만 본다(후보 화면의 "전부 넣어 줘"는 후보 고르기, 준비 질문의 "맛집 추가해 줘"는 그 질문의 답).
- 빼기·바꾸기는 서버 연산이 없어 규칙에 넣지 않았다(되묻기·LLM 몫).
- 고친 결과는 다시 승인이 필요한 새 초안이다(승인 게이트는 그대로).
"""

import asyncio

import pytest

import schemas as s
from app import main
from nlu import llm as L
from nlu.edits import edit_slots, named_add_stop
from nlu.understand import understand

from test_server_revise import demo_server, drafted, http, revise, status, stops, wide_corridor  # noqa: F401

APPROVE = s.PendingQuestion(question_id="approve:p1", kind="approve_proposal", proposal_id="p1")


@pytest.fixture(autouse=True)
def llm_off():
    L.install()
    yield
    L.install()


def read(text, pending=APPROVE, drafts=True):
    ctx = s.UnderstandContext(session_id="s", trip_id="t", mode="travel", pending_question=pending,
                              open_proposals=[s.ProposalSummary(id="p1", trigger="user", reason="r")] if drafts else [])
    return asyncio.run(understand(text, ctx))


@pytest.mark.parametrize("text, slots", [
    ("한 곳 더 넣어 줘", {"op": "add_stop"}), ("경유지 하나 추가해 줘", {"op": "add_stop"}),
    ("한 곳 더 끼워 줄래", {"op": "add_stop"}), ("추가 한 곳만", {"op": "add_stop"}),
    ("황리단길도 넣어 줘", {"op": "add_stop", "place": "황리단길"}), ("카페 하나 더 넣어 줘", {"op": "add_stop", "place": "카페"}),
    ("중간에 서점도 하나 넣어 줘", {"op": "add_stop", "place": "서점"}),
    ("동궁과 월지 하나 더 추가", {"op": "add_stop", "place": "동궁과월지"}),
    ("기념품 가게도 넣자", {"op": "add_stop", "place": "기념품가게"}),
    ("순서 좀 바꿔 줘", {"op": "reorder"}), ("빠른 순서로 바꿔 줘", {"op": "fastest"}),
])
def test_edit_phrases_on_a_draft(text, slots):
    intent = read(text)
    assert (intent.type, intent.slots, intent.source) == (s.IntentType.EDIT_PLAN, slots, "rule")
    s.validate_slots(intent)


@pytest.mark.parametrize("text", [
    "카페 말고 다른 데 넣어 줘",  # "대릉원 빼 줘"는 2026-12-21부터 remove_stop(tests/test_remove_stop.py) "그거 넣어 줘", "그걸로 추가해 줘", "안 넣어 줘", "다시 추가해 줘",
    "황리단길도 넣어 줄 수 있어?", "대릉원 대신 첨성대로 바꿔 줘", "황리단길도 들르자",
])
def test_not_edit_rules(text):
    intent = read(text)
    assert not (intent.source == "rule" and intent.type == s.IntentType.EDIT_PLAN)


def test_named_add_is_read_only_while_a_draft_is_asked():
    mood = s.PendingQuestion(question_id="prep:t:mood", kind="condition_value", condition_key="mood")
    assert read("맛집 추가해 줘", mood).type != s.IntentType.EDIT_PLAN
    assert read("황리단길도 넣어 줘", None).slots == {"op": "add_stop", "place": "황리단길"}  # 버튼으로 연 초안(질문 없음)
    assert read("황리단길도 넣어 줘", None, drafts=False).type != s.IntentType.EDIT_PLAN  # 열린 초안이 없으면 보지 않는다
    assert edit_slots("황리단길도 넣어 줘") is None and named_add_stop("황리단길도 넣어 줘") == {"op": "add_stop", "place": "황리단길"}


def test_candidate_picks_and_mixed_answers_are_not_named_adds():
    ctx = s.UnderstandContext(session_id="s", trip_id="t", mode="travel", candidate_ids=["c1", "c2", "c3", "c4"])
    assert asyncio.run(understand("전부 넣어 줘", ctx)).type != s.IntentType.EDIT_PLAN  # 후보 화면(초안 없음)
    for text in ("응 그렇게 해 그리고 카페도 넣어줘", "여행 후보에 넣어 줘", "전부 넣어 줘", "후보 목록에 넣어 줘"):
        assert named_add_stop(text) is None, text


@pytest.mark.parametrize("text", [
    "이건 나중에 다시 보자", "결정 나중에 할래", "아직은 보류요", "그건 다음 기회에 할게", "잠깐 미뤄 두자", "그건 나중으로 미뤄 줘",
    "지금은 결정 못 하겠어요", "일단 넘어가고 나중에 할게요",
])
def test_later_phrases_are_hold(text):
    intent = read(text)
    assert (intent.type, intent.slots) == (s.IntentType.HOLD, {"proposal_id": "p1"})


@pytest.mark.parametrize("text", ["아까 코스로 되돌려 줘", "이전 코스로 되돌려 줘", "전에 짠 거로 돌아가자"])
def test_revert_phrases(text):
    intent = read(text, None)
    assert (intent.type, intent.slots) == (s.IntentType.REVERT, {"which": "previous"})


@pytest.mark.parametrize("text", ["응", "아니", "그래", "싫어"])
def test_yes_and_no_are_unchanged(text):
    assert read(text).type in (s.IntentType.APPROVE, s.IntentType.REJECT)


# --- 파이프라인: 말로 고친 초안 = 버튼으로 고친 초안 ----------------------------------------------------------


@pytest.mark.pipeline
def test_saying_a_via_name_adds_that_place_like_the_button(http, wide_corridor):
    spoken, old = drafted(http)
    option = old["via_options"][0]
    reply = spoken.say("%s도 넣어 줘" % option["name"])
    [new] = [p for p in main.core.proposals(spoken.trip_id) if p.status == "open"]
    assert reply.pending_question.proposal_id == new.id and status(old["id"]) == "stale"
    assert option["place_id"] in [x.place_id for x in new.proposed.stops]
    pressed, other = drafted(http)
    button = revise(pressed, other, op="add_stop", place_id=option["place_id"]).json()["proposal"]
    assert [x.place_id for x in new.proposed.stops] == stops(button)


@pytest.mark.pipeline
def test_saying_a_name_that_is_not_a_via_option_changes_nothing(http, wide_corridor):
    demo, old = drafted(http)
    demo.say("우주정거장도 넣어 줘")
    assert [p.id for p in main.core.proposals(demo.trip_id) if p.status == "open"] == [old["id"]]


@pytest.mark.pipeline
def test_saying_fastest_opens_a_new_draft_that_still_needs_approval(http):
    demo, old = drafted(http)
    reply = demo.say("빠른 순서로 바꿔 줘")
    [new] = [p for p in main.core.proposals(demo.trip_id) if p.status == "open"]
    assert new.id != old["id"] and reply.pending_question.proposal_id == new.id
    assert sorted(x.place_id for x in new.proposed.stops) == sorted(stops(old))
