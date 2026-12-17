"""이름·번호로 여러 곳 고르기: 규칙(nlu/rules.match_pick), 이름 → 번호(app/pipeline.ranks_from_names), 버튼 경로와 같은 결과."""

import asyncio

import pytest

import schemas as s
import stubs
from app.core import Core
from app.events import EventBus
from app.main import fixed_plan
from app.metrics import MetricStore
from app.pipeline import CONFIRM_COURSE, COURSE_TOO_MANY, NAME_AMBIGUOUS, NAME_NOT_IN_LIST, REREAD_LIST, ranks_from_names
from app.store import MemoryStore
from nlu import place_names
from nlu.understand import understand_rules
from test_pipeline_approve import FixedM2, I, intent, say

# 화면 목록(주제 4x4) 모양의 16곳. 서버 이름 그대로(별칭 표의 키)와 표에 없는 곳을 섞는다.
NAMES = ["국립경주박물관", "여미온 황리단길점", "보문호반길", "월정교", "대릉원", "동궁과 월지", "양남 주상절리", "불국사",
         "첨성대", "경북천년숲정원", "대왕암공원", "통도사", "태화강 국가정원", "장생포 고래박물관", "카페능", "황남밀면"]


def candidates(names=NAMES):
    base = stubs.load("m4").recommend(None, [], [])[0]
    return [base.model_copy(update={"id": "cand-%d" % i, "place_id": "place-%d" % i, "rank": i,
                                    "place": s.PlaceSummary(name=name, data_source="team")})
            for i, name in enumerate(names, 1)]


def listed(names=NAMES):
    """여행(세션 s) + 이름 있는 후보 목록 v1."""
    core = Core(MemoryStore(), EventBus(), MetricStore())
    trip = core.create_trip(s.TripCreate(request_id="t", session_id="s"))
    asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id="rec", base_version=1),
                               lambda _snapshot: candidates(names)))
    return core, trip


def ctx(n=16, pending=None):
    return s.UnderstandContext(session_id="s", candidate_ids=["cand-%d" % i for i in range(1, n + 1)],
                               pending_question=pending)


def rule(text, context=None):
    found = understand_rules(text, context or ctx())
    return None if found is None else (found.type, found.slots, found.clarify_question_id)


@pytest.fixture
def planned(monkeypatch):
    """일정 엔진(M5 stub)에 넘어간 장소 목록. stub 일정은 늘 같은 장소를 돌려주므로 넘긴 값으로 비교한다."""
    m5, asked = stubs.load("m5"), []
    real = m5.plan
    monkeypatch.setattr(m5, "plan", lambda stops, ledger: asked.append(list(stops)) or real(stops, ledger))
    return asked


def opened(core, trip):
    return [p for p in core.store.proposals_for_trip(trip.id) if p.status == "open"]


SEEN = s.Observed(list_version=1)

# --- 규칙 -----------------------------------------------------------------------------


@pytest.mark.parametrize("text,slots", [
    ("월정교랑 대릉원으로 코스 짜줘", {"names": ["월정교", "대릉원"]}),
    ("첨성대 골라줘", {"names": ["첨성대"]}),
    ("불국사하고 동궁과 월지 고를게요", {"names": ["불국사", "동궁과월지"]}),
    ("황리단길 맛집으로 해줘", {"names": ["황리단길맛집"]}),
    ("보문호로 갈래", {"names": ["보문호"]}),
    ("양남주상절리를 담아줘", {"names": ["양남주상절리"]}),
    ("1번이랑 월정교 담아줘", {"names": ["1번", "월정교"]}),
    ("1번이랑 3번으로 코스 짜줘", {"ranks": [1, 3]}),
    ("2번 5번 7번 골라줘", {"ranks": [2, 5, 7]}),
    ("첫 번째랑 세 번째 고를게", {"ranks": [1, 3]}),
    ("12번이랑 16번으로 해줘", {"ranks": [12, 16]}),
])
def test_pick_rule_matches(text, slots):
    assert rule(text) == (I.SELECT_CANDIDATE, slots, None)


@pytest.mark.parametrize("text", [
    "경주 가자", "대왕암공원 가자", "월정교 가자", "월정교 좋아", "월정교랑 골라줘",  # 동사 없음·잇는 말로 끝남
    "서울숲으로 고를게", "월정 골라줘", "월정교 앞 카페 골라줘",                    # 별칭 표에 없는 말·이름 일부
])
def test_pick_rule_does_not_match(text):
    assert rule(text) is None


def test_name_rule_needs_a_list_and_skips_the_destination_question():
    assert rule("대왕암공원으로 갈래", ctx(n=0)) is None  # 목록이 없으면 목적지 말일 수 있다: 다음 단계로
    where = s.PendingQuestion(question_id="ask.destination", kind="destination")
    assert rule("대왕암공원으로 갈래", ctx(pending=where)) is None
    assert rule("1번이랑 3번 골라줘", ctx(n=0))[2] == "clarify.no_candidates"
    assert rule("1번이랑 17번 골라줘")[2] == "clarify.rank_out_of_range"


def test_single_number_rule_is_unchanged():
    assert rule("2번") == (I.SELECT_CANDIDATE, {"ranks": [2]}, None)
    assert rule("두 번째 거로 해줘") == (I.SELECT_CANDIDATE, {"ranks": [2]}, None)


# --- 이름 → 번호 ------------------------------------------------------------------------


@pytest.mark.parametrize("names,ranks", [
    (["월정교", "대릉원"], [4, 5]),
    (["월 정 교"], [4]),                         # 띄어쓰기
    (["동궁과월지"], [6]), (["월지"], [6]),       # 별칭
    (["황리단길 맛집"], [2]), (["여미온 황리단길"], [2]), (["여미온황리단길점"], [2]),  # 화면 이름·"점" 뗀 이름
    (["보문호"], [3]), (["주상절리로"], [7]),      # 별칭 + 조사
    (["1번", "월정교"], [1, 4]), (["세 번째", "첨성대"], [3, 9]),
    (["황리단길"], [2]), (["경주박물관"], [1]), (["안압지로"], [6]), (["천년숲정원"], [10]),  # 줄인 이름
    (["태화강"], [13]), (["고래박물관"], [14]),
    (["카페능"], [15]),                           # 별칭 표에 없는 곳도 서버 이름 그대로는 맞는다
])
def test_names_become_ranks(names, ranks):
    assert ranks_from_names(names, candidates()) == (ranks, None)


@pytest.mark.parametrize("names", [["월정교", "서울숲"], ["월정"], ["황리단"], ["국립경주"], []])
def test_any_unknown_name_picks_nothing(names):
    assert ranks_from_names(names, candidates()) == (None, NAME_NOT_IN_LIST)


def test_alias_matching_two_places_is_ambiguous():
    both = candidates(["보문호반길", "보문호", "월정교"])  # "보문호"는 2번의 이름이자 1번의 별칭
    assert ranks_from_names(["보문호"], both) == (None, NAME_AMBIGUOUS)
    assert ranks_from_names(["보문호반길", "월정교"], both) == ([1, 3], None)


def test_alias_table_has_the_requested_places():
    assert set(place_names.ALIASES) == {
        "국립경주박물관", "장생포 고래박물관", "여미온 황리단길점", "보문호", "보문호반길", "태화강 국가정원", "통도사",
        "대왕암공원", "월정교", "대릉원", "동궁과 월지", "양남 주상절리", "불국사", "울산시립미술관", "간절곶", "첨성대", "경북천년숲정원"}
    assert place_names.ALIASES["여미온 황리단길점"] == ["황리단길 맛집", "황리단길"]
    assert place_names.ALIASES["보문호반길"] == ["보문호"]


# --- 파이프라인: 번호 경로·버튼 경로와 같은 결과 -----------------------------------------
# 지금 main의 목록은 5곳까지다(MAX_CANDIDATES). 16곳 목록은 prep-flow 작업에서 늘어난다. 그래서 앞 5곳으로 본다.


def test_spoken_names_open_the_same_course_as_the_button(planned):
    voice, trip = listed()
    reply = say(voice, text="월정교랑 대릉원으로 코스 짜줘", observed=SEEN).reply
    assert reply.template_id == CONFIRM_COURSE
    [by_voice] = opened(voice, trip)

    button, trip_b = listed()
    asyncio.run(button.create_itinerary(s.ItineraryCreate(request_id="b", trip_id=trip_b.id,
                                                          candidate_ids=["cand-4", "cand-5"], list_version=1),
                                        fixed_plan))
    [by_button] = opened(button, trip_b)
    assert planned == [["place-4", "place-5"], ["place-4", "place-5"]]
    assert by_voice.proposed.model_dump(exclude={"id", "trip_id"}) == by_button.proposed.model_dump(exclude={"id", "trip_id"})


@pytest.mark.parametrize("text", ["1번이랑 월정교 담아줘", "1번이랑 4번으로 코스 짜줘"])
def test_mixed_and_numbers_match_the_number_path(text, planned):
    core, trip = listed()
    assert say(core, text=text, observed=SEEN).reply.template_id == CONFIRM_COURSE
    assert planned == [["place-1", "place-4"]] and len(opened(core, trip)) == 1


def test_llm_names_take_the_same_path(planned):
    core, trip = listed()
    m2 = FixedM2(intent(I.SELECT_CANDIDATE, confidence=0.95, source="llm", slots={"names": ["월정교", "황리단길 맛집"]}))
    assert say(core, m2, text="월정교랑 황리단길 맛집", observed=SEEN).reply.template_id == CONFIRM_COURSE
    assert planned == [["place-4", "place-2"]]


@pytest.mark.parametrize("names,template", [
    (["월정교", "서울숲"], NAME_NOT_IN_LIST),
    (["월정교", "17번"], REREAD_LIST),  # 범위 밖 번호는 번호 경로가 막는다
])
def test_failed_names_open_nothing(names, template):
    core, trip = listed()
    reply = say(core, FixedM2(intent(I.SELECT_CANDIDATE, slots={"names": names})), observed=SEEN).reply
    assert reply.template_id == template
    assert core.store.proposals_for_trip(trip.id) == []


def test_ambiguous_name_asks_for_a_number():
    core, trip = listed(["보문호반길", "보문호", "월정교"])
    reply = say(core, FixedM2(intent(I.SELECT_CANDIDATE, slots={"names": ["보문호"]})), observed=SEEN).reply
    assert reply.template_id == NAME_AMBIGUOUS and core.store.proposals_for_trip(trip.id) == []


def test_names_need_the_seen_list_like_numbers():
    core, trip = listed()
    assert say(core, text="월정교랑 대릉원으로 코스 짜줘").reply.template_id == REREAD_LIST
    assert core.store.proposals_for_trip(trip.id) == []


def test_too_many_names_are_refused_where_numbers_are():
    """이름 경로도 번호로 바꾼 뒤 같은 상한(core.pick_limit, 1.5.3)에서 거절한다. 목록이 5곳(목적지 흐름)이라 5곳을 고른다."""
    five = ["국립경주박물관", "황리단길 맛집", "보문호", "월정교", "대릉원"]
    assert ranks_from_names(five, candidates()) == ([1, 2, 3, 4, 5], None)
    for slots in ({"names": five}, {"ranks": [1, 2, 3, 4, 5]}):
        core, trip = listed()
        reply = say(core, FixedM2(intent(I.SELECT_CANDIDATE, slots=slots)), observed=SEEN).reply
        assert reply.template_id == COURSE_TOO_MANY and core.store.proposals_for_trip(trip.id) == []


@pytest.mark.parametrize("text", ["코스 만들어 줘", "코스 짜 줘", "알아서 코스 짜 줘", "그 외 장소 보여줘"])
def test_pick_rule_leaves_main_rules_alone(text):
    """계약 1.5.3의 course_pick 문구·화면 문구는 고르기 규칙(match_pick)에 걸리지 않는다."""
    from nlu import rules
    from nlu.normalize import normalize
    assert rules.match_pick(normalize(text)) is None
    found = understand_rules(text, ctx())
    assert found is None or found.slots.get("names") is None
