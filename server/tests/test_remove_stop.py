"""방문지 빼기(remove_stop)와 "다른 후보 보여 줘" 재추천(2026-12-21 주인 결정).

- remove_stop은 계약 1.5에 있던 연산이다(schemas 그대로). 버튼(POST /v1/proposals/{id}/revise)과 말이 같은 core 연산을 쓴다.
  결과는 옛 초안을 stale(replaced_by)로 닫고 연 새 초안이고, 확정은 승인 게이트로만 한다.
- 말: "대릉원 빼 줘", "카페는 빼고 가자", "두 번째 곳 지워 줘". 열린 코스 초안이 있고 다른 질문이 걸려 있지 않을 때,
  다른 규칙이 모두 맞지 않은 뒤에만 본다. 가리키는 말("그거", "그 카페"), "마지막 곳", "2번", "취소해", 조건 말은 받지 않는다.
- "다른 후보 보여 줘": 질문도 열린 초안도 없을 때 후보 다시 추천(recommend)이다. 확정 코스는 바꾸지 않는다.
실제 API 호출·키·서버 기동 없음(TestClient, STUB_MODE m3,m7 엔진).
"""

import asyncio

import pytest

import schemas as s
from app import main
from nlu.edits import named_remove_stop
from nlu.recommends import asks_other_candidates
from nlu.understand import understand
from scripts.rules_coverage import run_full
from test_mvp_demo import Demo, new_id
from test_server_revise import demo_server, drafted, http, pending, resolved, revise, status, stops, version  # noqa: F401

APPROVE = s.PendingQuestion(question_id="ask.confirm_course", kind="approve_proposal", proposal_id="p1")
DRAFT = [s.ProposalSummary(id="p1", trigger="user", reason="r")]


def ctx(pending=APPROVE, drafts=True, **more):
    return s.UnderstandContext(session_id="s", trip_id="t", mode="travel", pending_question=pending,
                               open_proposals=DRAFT if drafts else [], **more)


def read(text, context=None):
    return asyncio.run(understand(text, context or ctx()))


# --- 말 규칙 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text, slots", [
    ("대릉원 빼 줘", {"place": "대릉원"}), ("카페는 빼고 가자", {"place": "카페"}), ("황리단길 뺄게요", {"place": "황리단길"}),
    ("월정교 빼고 나머지만 가", {"place": "월정교"}), ("서점은 안 가도 돼", {"place": "서점"}),
    ("전망대는 생략할래요", {"place": "전망대"}), ("대릉원만 빼고 가자", {"place": "대릉원"}),
    ("불국사는 제외해 주세요", {"place": "불국사"}), ("기념품 가게 지워 줘", {"place": "기념품가게"}),
    ("하이 메이트, 첨성대 빼줘", {"place": "첨성대"}),
    ("두 번째 곳 지워 줘", {"rank": 2}), ("세 번째 장소 빼 줘", {"rank": 3}), ("첫 번째 곳 빼", {"rank": 1}),
])
def test_remove_phrases_on_a_draft(text, slots):
    intent = read(text)
    assert (intent.type, intent.slots, intent.source) == (s.IntentType.EDIT_PLAN, {"op": "remove_stop", **slots}, "rule")
    s.validate_slots(intent)


@pytest.mark.parametrize("text", [
    "빼 주세요", "거기는 안 가도 돼", "그 카페 지워", "그 식당은 빼고 가자", "아 그거 빼 줘", "마지막 곳은 취소해",
    "주차는 빼 줘", "주차 조건 빼줘", "전부 빼 줘", "2번은 빼 줘", "응 빼 줘", "아니 빼지 마", "대릉원 빼지 마",
    "대릉원 빼 줄 수 있어?", "대릉원 대신 첨성대로 바꿔 줘", "실내 조건 빼 줘",
])
def test_not_remove_rules(text):
    intent = read(text)
    assert not (intent.source == "rule" and intent.type == s.IntentType.EDIT_PLAN and intent.slots.get("op") == "remove_stop")


def test_remove_phrases_need_an_open_draft_and_no_other_question():
    mood = s.PendingQuestion(question_id="prep:t:mood", kind="condition_value", condition_key="mood")
    destination = s.PendingQuestion(question_id="prep:t:destination", kind="condition_value", condition_key="destination")
    assert read("대릉원 빼 줘", ctx(mood)).type != s.IntentType.EDIT_PLAN
    assert read("양평은 빼줘", ctx(destination, drafts=False)).type != s.IntentType.EDIT_PLAN
    assert read("대릉원 빼 줘", ctx(None, drafts=False)).type != s.IntentType.EDIT_PLAN  # 초안이 없다
    assert read("대릉원 빼 줘", ctx(None)).slots == {"op": "remove_stop", "place": "대릉원"}  # 버튼으로 연 초안(질문 없음)


@pytest.mark.parametrize("text", ["대릉원 빼 줘", "두 번째 곳 지워 줘", "카페는 빼고 가자"])
def test_remove_never_reads_as_approve_or_reject(text):
    assert run_full(text, ctx()) == "edit_plan"
    assert named_remove_stop(text) is not None


@pytest.mark.parametrize("text", ["다른 후보 보여 줘", "다른 후보 또 보여 줘", "이거 말고 또 추천해 줘", "다른 코스 더 없어요?",
                                  "다시 골라 줘", "다시 골라 주세요 다른 걸로", "다른 데 추천해 줘", "새로 추천해 줘",
                                  "다시 추천해 줘", "또 추천해 줘"])
def test_other_candidates_is_a_new_recommendation(text):
    assert asks_other_candidates(text)
    intent = read(text, ctx(None, drafts=False, candidate_ids=["c1", "c2", "c3"]))
    assert (intent.type, intent.source) == (s.IntentType.RECOMMEND, "rule")


@pytest.mark.parametrize("text", ["다른 후보 보여 줘", "다시 골라 줘"])
def test_other_candidates_is_not_read_while_a_draft_or_a_question_is_open(text):
    assert read(text, ctx()).type != s.IntentType.RECOMMEND  # 초안 승인 질문(주인 결정 전: 승인 게이트에 닿는다)
    assert read(text, ctx(None)).type != s.IntentType.RECOMMEND  # 열린 초안
    mood = s.PendingQuestion(question_id="prep:t:mood", kind="condition_value", condition_key="mood")
    assert read(text, ctx(mood, drafts=False)).type != s.IntentType.RECOMMEND


@pytest.mark.parametrize("text", ["다른 후보 보여 주지 마", "다른 후보도 더 말해줘", "전부 다시 골라 줘", "추천"])
def test_not_other_candidates(text):
    assert not asks_other_candidates(text)


# --- 버튼(POST /revise op=remove_stop) --------------------------------------------------------------------


def test_remove_opens_a_new_draft_without_that_stop_and_closes_the_old_one(http):
    demo, old = drafted(http)
    first, second = stops(old)
    response = revise(demo, old, op="remove_stop", place_id=first)
    assert response.status_code == 200, response.text
    new = response.json()["proposal"]
    assert stops(new) == [second] and new["status"] == "open" and new["trigger"] == "user"
    assert status(old["id"]) == "stale" and resolved(demo)[-1].replaced_by == new["id"]
    assert version(demo) == 0  # 확정본은 그대로(승인 게이트로만 바뀐다)


def test_remove_by_rank_is_the_same_as_by_place(http):
    demo, old = drafted(http)
    by_rank = revise(demo, old, op="remove_stop", rank=2).json()["proposal"]
    other, again = drafted(http)
    by_place = revise(other, again, op="remove_stop", place_id=stops(again)[1]).json()["proposal"]
    assert stops(by_rank) == stops(by_place) == [stops(old)[0]]


def test_same_request_id_gives_the_same_removal(http):
    demo, old = drafted(http)
    first = revise(demo, old, request_id="rm-same", op="remove_stop", rank=1)
    again = revise(demo, old, request_id="rm-same", op="remove_stop", rank=1)
    assert first.json()["proposal"] == again.json()["proposal"] and again.json()["replayed"] is True
    assert len([p for p in main.core.proposals(demo.trip_id) if p.status == "open"]) == 1


@pytest.mark.parametrize("body, code", [
    ({"op": "remove_stop", "place_id": "nowhere"}, (422, "VALIDATION_ERROR")),
    ({"op": "remove_stop", "rank": 9}, (422, "VALIDATION_ERROR")),
    ({"op": "remove_stop"}, (409, "INVALID_STATE")),
])
def test_refused_removals_change_nothing(http, body, code):
    demo, old = drafted(http)
    response = revise(demo, old, **body)
    assert (response.status_code, response.json()["code"]) == code
    assert status(old["id"]) == "open" and resolved(demo) == []


def test_the_last_remaining_stop_cannot_be_removed(http):
    demo, old = drafted(http)
    one = revise(demo, old, op="remove_stop", rank=1).json()["proposal"]
    response = revise(demo, one, op="remove_stop", rank=1)
    assert (response.status_code, response.json()["code"]) == (409, "INVALID_STATE")
    assert status(one["id"]) == "open"


# --- 말 턴 ------------------------------------------------------------------------------------------------


def _name(proposal, index):
    return proposal["proposed"]["stops"][index]["place"]["name"]


@pytest.mark.pipeline
def test_saying_remove_gives_the_same_draft_as_the_button_and_still_needs_approval(http):
    spoken, old = drafted(http)
    name = _name(old, 0)
    reply = spoken.say("%s 빼 줘" % name, proposal_id=old["id"])
    [new] = [p for p in main.core.proposals(spoken.trip_id) if p.status == "open"]
    assert reply.pending_question.proposal_id == new.id and status(old["id"]) == "stale"
    if not new.violations:
        assert reply.template_id == "revise.removed" and reply.text.startswith(name)
    assert version(spoken) == 0

    pressed, other = drafted(http)
    button = revise(pressed, other, op="remove_stop", rank=1).json()["proposal"]
    assert [x.place_id for x in new.proposed.stops] == stops(button)

    assert spoken.say("응", proposal_id=old["id"]).template_id != "ack.approved.course"  # 옛 초안의 늦은 "응"
    assert version(spoken) == 0
    assert spoken.say("응", proposal_id=new.id).template_id == "ack.approved.course"
    assert version(spoken) == 1


@pytest.mark.pipeline
def test_saying_an_unknown_stop_changes_nothing(http):
    demo, old = drafted(http)
    before = pending(demo)
    reply = demo.say("첨성대 빼 줘", proposal_id=old["id"])
    assert reply.template_id == "revise.remove_unknown"
    assert status(old["id"]) == "open" and resolved(demo) == []
    assert pending(demo) == before  # 걸려 있던 질문은 그대로


@pytest.mark.pipeline
def test_saying_remove_on_a_one_stop_draft_keeps_it(http):
    demo, old = drafted(http)
    one = revise(demo, old, op="remove_stop", rank=1).json()["proposal"]
    reply = demo.say("첫 번째 곳 빼 줘", proposal_id=one["id"])
    assert reply.template_id == "revise.last_stop" and status(one["id"]) == "open"


@pytest.mark.pipeline
def test_saying_other_candidates_recomputes_the_list_and_opens_nothing(http):
    demo = Demo(http)
    first = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    reply = demo.say("다른 후보 보여 줘")
    assert reply.template_id.startswith("rec."), reply.template_id
    assert main.core.proposals(demo.trip_id) == [] and version(demo) == 0
    with main.core.store.transaction():
        listed = main.core.store.get_trip(demo.trip_id)
    assert listed.trip.list_version > first["list_version"]


# --- 열린 변경안 종류(2026-12-21 점검 보고 중간 위험 2) ---------------------------------------------------


@pytest.mark.parametrize("trigger", ["rest", "rain", "delay", "revert"])
@pytest.mark.parametrize("text", ["카페는 빼고 가자", "카페도 넣어 줘", "대릉원 빼 줘", "황리단길도 넣어 줘"])
def test_named_edits_are_not_read_when_only_a_situation_proposal_is_open(trigger, text):
    """카페 휴식안·상황안만 열려 있으면 이름 말한 더하기·빼기를 보지 않는다(이전처럼 되묻기·다음 단계)."""
    only = [s.ProposalSummary(id="p1", trigger=trigger, reason="r")]
    context = s.UnderstandContext(session_id="s", trip_id="t", mode="travel", pending_question=APPROVE, open_proposals=only)
    assert run_full(text, context) != "edit_plan"


@pytest.mark.parametrize("text, slots", [("카페는 빼고 가자", {"op": "remove_stop", "place": "카페"}),
                                         ("황리단길도 넣어 줘", {"op": "add_stop", "place": "황리단길"})])
def test_named_edits_still_read_when_a_user_draft_is_open_beside_a_situation_proposal(text, slots):
    both = [s.ProposalSummary(id="p0", trigger="rest", reason="r"), s.ProposalSummary(id="p1", trigger="user", reason="r")]
    intent = read(text, s.UnderstandContext(session_id="s", trip_id="t", mode="travel", pending_question=APPROVE,
                                            open_proposals=both))
    assert (intent.type, intent.slots) == (s.IntentType.EDIT_PLAN, slots)

