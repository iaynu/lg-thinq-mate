"""계약 1.5.3 추가(UI 새 버전, Fable 12/16 확정): 분위기 여러 개(mood 목록)·view 보기, 서버가 골라 두는 코스
(RecommendResponse.course_pick)와 "코스 만들어 줘", 화면이 조건을 한 번에 저장한 뒤의 음성 준비 질문.

STUB_MODE=m3,m7(실제 말 이해 규칙과 엔진, 양평 fixture), TRAVEL_SIM_START 2026-12-19 10:00. LLM 키는 없다."""

import pytest

import schemas as s
from app import main, prep
from app.core import course_pick, stored_value
from test_ask_questions import ask, press
from test_destination_voice import Voice, waiting
from test_mood import ORDERS, patch, recommend, start
from test_mood import demo_server, http  # noqa: F401  (autouse 시연 환경)
from test_mvp_demo import Demo
from test_mvp_flow import open_proposals
from stubs import m4 as stub_m4
from travel import taste

pytestmark = pytest.mark.pipeline


def mood_of(demo):
    ledger = demo.ledger()
    return ledger["version"], next((c["value"] for c in ledger["conditions"] if c["key"] == "mood"), None)


# --- mood: 값 하나 또는 목록 -------------------------------------------------------------------------


def test_mood_order_is_one_list():
    assert s.MOOD_VALUES == tuple(taste.MOODS)  # 저장 순서 = 추천 취향 표의 순서
    assert stored_value("mood", ["culture", "food", "food"]) == ["food", "culture"]
    assert stored_value("mood", ["view"]) == "view"  # 1개짜리 목록은 문자열
    assert stored_value("mood", "food") == "food"
    assert stored_value("companions", ["solo"]) == ["solo"]  # 다른 키는 그대로
    with pytest.raises(ValueError):
        stored_value("mood", [])


def test_a_mood_list_is_stored_sorted_and_a_reordered_resend_keeps_the_version(http):
    demo = start(http)
    patch(demo, mood=["culture", "food", "culture"]).raise_for_status()
    version, value = mood_of(demo)
    assert value == ["food", "culture"]
    patch(demo, mood=["food", "culture"]).raise_for_status()  # 순서만 다른 재전송
    patch(demo, mood=["culture", "food"]).raise_for_status()
    assert mood_of(demo) == (version, ["food", "culture"])


def test_one_button_and_a_voice_answer_make_the_same_ledger(http):
    """화면에서 분위기 1개를 고른 목록(["food"])과 말로 한 답("맛집")이 같은 원장이다."""
    button = Demo(http)
    first = ask(button, "mood").json()["reply"]["pending_question"]
    patch_version = button.ledger()["version"]
    response = http.patch("/v1/trips/%s/conditions" % button.trip_id, json={
        "request_id": "ui-mood-1", "base_version": patch_version,
        "set": [{"key": "mood", "value": ["food"], "scope": "trip", "source": "touch"}]})
    response.raise_for_status()

    voice = Demo(http)
    asked = ask(voice, "mood").json()["reply"]["pending_question"]
    assert asked["choices"] == first["choices"]
    voice.say("맛집")
    assert mood_of(button)[1] == mood_of(voice)[1] == "food"


@pytest.mark.parametrize("value", [[], ["food", "분위기 좋은"], ["food", 1]])
def test_a_bad_mood_list_changes_nothing(http, value):
    demo = start(http)
    before = demo.ledger()
    response = patch(demo, mood=value, parking=True)
    assert (response.status_code, response.json()["code"]) == (422, "VALIDATION_ERROR")
    assert demo.ledger() == before


def test_a_mood_list_changes_ranks_like_its_moods(http):
    """여러 분위기는 같은 업종·태그의 큰 가중치를 쓴다. 하나만 고른 목록은 그 분위기와 같은 순서다."""
    one = start(http, mood=["view"])
    assert [c["place_id"] for c in recommend(one)["candidates"]] == ORDERS["view"]
    both = start(http, mood=["food", "view"])
    listed = recommend(both)["candidates"]
    reasons = " ".join(r for c in listed for r in c["taste"]["reasons"])
    assert "맛집에 어울리는" in reasons and "풍경·산책에 어울리는" in reasons


def test_mood_weights_take_the_larger_value():
    merged = taste._merged(["relaxed", "food"])
    assert merged.categories["카페"] == 0.5  # relaxed 0.5, food 0.3 → 더하지 않고 큰 값
    assert merged.label == "느긋한 휴식·맛집"
    assert taste._merged("food") is taste.MOODS["food"] and taste._merged(["없는 값"]) is None


def test_view_is_a_choice_of_the_mood_question(http):
    demo = Demo(http)
    asked = ask(demo, "mood").json()["reply"]["pending_question"]
    assert [c["value"] for c in asked["choices"]] == ["relaxed", "food", "culture", "view", "skip"]
    press(demo, "view", asked["question_id"])
    assert mood_of(demo)[1] == "view"
    assert not hasattr(prep, "EXTRA_VALUES")  # "말로만 받는 값"은 없다


# --- course_pick: 서버가 골라 두는 코스 ---------------------------------------------------------------


def candidate(rank, score, violated=False):
    base = stub_m4.recommend(None, [], [])[0]  # 모양만 빌린다(판정 한 개)
    check = base.checks[0].model_copy(update={"state": "violated" if violated else "met"})
    return base.model_copy(update={"id": "c%d" % rank, "rank": rank, "checks": [check],
                                   "taste": s.Taste(score=score, reasons=[])})


def test_course_pick_rule():
    listed = [candidate(1, 0.2), candidate(2, 0.9, violated=True), candidate(3, 0.5), candidate(4, 0.5),
              candidate(5, 0.7)]
    assert course_pick(listed) == ["c5", "c3", "c4"]  # 위반 빼고 점수 순, 같으면 rank 순, 3곳까지
    assert course_pick(listed[:2]) == ["c1"]  # 모자라면 있는 만큼
    assert course_pick([candidate(1, 0.9, violated=True)]) == []  # 없으면 빈 목록(채우지 않는다)
    assert s.MAX_COURSE_PICK == 3 <= s.MAX_STOPS - 1  # 목적지가 있어도 담을 수 있는 수


def test_recommend_response_carries_course_pick_without_violations(http):
    demo = start(http, walking="avoid", mood="view")  # 산책로는 점수가 가장 높지만 많이 걸어야 한다(위반)
    listed = recommend(demo)
    by_id = {c["id"]: c for c in listed["candidates"]}
    picked = listed["course_pick"]
    assert 1 <= len(picked) <= s.MAX_COURSE_PICK
    assert all("violated" not in [x["state"] for x in by_id[i]["checks"]] for i in picked)
    assert "fx-riverwalk" not in [by_id[i]["place_id"] for i in picked]
    scores = [by_id[i]["taste"]["score"] for i in picked]
    assert scores == sorted(scores, reverse=True)


def test_button_course_pick_and_spoken_course_make_the_same_draft(http):
    """화면 [코스 만들기](course_pick ID로 POST /v1/itineraries)와 말 "코스 만들어 줘"가 같은 코스 초안이다."""
    drafts = []
    for by_voice in (False, True):
        demo = start(http, mood="food")
        listed = recommend(demo)
        if by_voice:
            reply = demo.say("코스 만들어 줘", list_version=listed["list_version"])
            assert reply.pending_question and reply.pending_question.kind == "approve_proposal"
            [draft] = open_proposals(demo)
            drafts.append([x.place_id for x in draft.proposed.stops])
        else:
            draft = demo.draft(listed["course_pick"], listed["list_version"])
            drafts.append([x["place_id"] for x in draft["proposed"]["stops"]])
    assert drafts[0] == drafts[1]


def test_spoken_course_without_a_fitting_place_makes_nothing(http, monkeypatch):
    demo = start(http, mood="food")
    listed = recommend(demo)
    monkeypatch.setattr("app.core.course_pick", lambda candidates: [])  # 맞는 곳이 없는 목록
    reply = demo.say("코스 만들어 줘", list_version=listed["list_version"])
    assert reply.template_id == "clarify.no_course_pick"
    assert open_proposals(demo) == []


def test_spoken_course_without_a_list_asks_for_a_recommendation(http):
    demo = start(http)
    reply = demo.say("코스 만들어 줘")
    assert reply.template_id in ("clarify.no_candidates", "clarify.reread_list")
    assert open_proposals(demo) == []


# --- 화면이 조건을 한 번에 저장한 뒤 --------------------------------------------------------------------


def save_all(demo, request_id="ui-save-all", **values):
    values = values or {"companions": "family", "mood": ["food", "view"], "return_by": "21:00"}
    sets = [{"key": k, "value": v, "scope": "trip", "source": "touch"} for k, v in values.items()]
    return demo.http.patch("/v1/trips/%s/conditions" % demo.trip_id, json={
        "request_id": request_id, "base_version": demo.ledger()["version"], "set": sets})


def test_saving_on_the_screen_drops_the_voice_question_for_those_keys(http):
    voice = Voice(http)
    asked = voice.start().pending_question
    assert asked.condition_key == "companions"
    before = voice.ledger()["version"]
    save_all(voice).raise_for_status()
    assert voice.ledger()["version"] == before + 1  # 한 번에 저장해 버전은 한 번 오른다
    assert waiting(voice) is None
    assert press(voice, "solo", asked.question_id).template_id == "clarify.question_gone"  # 늦은 버튼
    voice.say("혼자")  # 늦은 말도 그 질문의 답이 되지 않는다
    companions = [c["value"] for c in voice.ledger()["conditions"] if c["key"] == "companions"]
    assert companions == ["family"]


def test_saving_other_keys_keeps_the_voice_question(http):
    voice = Voice(http)
    asked = voice.start().pending_question
    save_all(voice, parking=True).raise_for_status()
    assert waiting(voice).question_id == asked.question_id


def test_a_resent_save_is_replayed_and_the_question_stays_gone(http):
    voice = Voice(http)
    voice.start()
    first = save_all(voice, request_id="ui-save-once")
    first.raise_for_status()
    version = voice.ledger()["version"]
    voice.post("/v1/trips/%s/ask" % voice.trip_id, key="companions")  # 화면이 다시 물었다(새 질문)
    again = voice.http.patch("/v1/trips/%s/conditions" % voice.trip_id, json={
        "request_id": "ui-save-once", "base_version": version - 1,
        "set": [{"key": k, "value": v, "scope": "trip", "source": "touch"}
                for k, v in {"companions": "family", "mood": ["food", "view"], "return_by": "21:00"}.items()]})
    assert again.status_code == 200 and voice.ledger()["version"] == version  # 같은 요청은 다시 하지 않는다
    assert waiting(voice).condition_key == "companions"  # 재전송이 새로 건 질문을 지우지 않는다


def test_saving_does_not_recommend_again(http):
    """REST 조건 변경은 추천을 다시 계산하지 않는다. 화면은 저장 뒤 추천을 다시 불러야 한다."""
    demo = start(http, mood="food")
    listed = recommend(demo)
    save_all(demo, mood=["view"]).raise_for_status()
    with main.core.store.transaction():
        assert main.core.store.get_trip(demo.trip_id).trip.list_version == listed["list_version"]
    stale = demo.http.post("/v1/itineraries", json={
        "request_id": "ui-old-list", "trip_id": demo.trip_id, "candidate_ids": listed["course_pick"][:1],
        "list_version": listed["list_version"]})
    assert (stale.status_code, stale.json()["code"]) == (409, "STALE_VERSION")
    fresh = recommend(demo)
    assert fresh["list_version"] == listed["list_version"] + 1 and fresh["course_pick"]
