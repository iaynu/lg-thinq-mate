"""발화 검사(nlu/checks.py)를 Anthropic 갈래에 씌운 것. 실제 API는 부르지 않는다(가짜 클라이언트).

INVENTED는 Claude가 발화에 없는 값을 지어낸 응답이다. 검사가 없으면 그대로 통과하고(test_..._without_the_checks),
검사가 있으면 되묻는다. 두 출력 방식(structured·plain)을 모두 본다.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

import schemas as s
from app.core import shutdown_engine_pool
from gate_helpers import fresh_core
from nlu import llm as L
from nlu import llm_schema as LS
from nlu.llm_types import LLM_FAILURES
from scripts.golden_context import golden_ctx, load_golden
from test_llm_core import FakeClient, install, last_metric, response, run_turn
from test_llm_plain import plain_text

I = s.IntentType
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=timezone(timedelta(hours=9)))
MODES = ("structured", "plain")


@pytest.fixture(autouse=True)
def fresh_state():
    L.install()
    shutdown_engine_pool()
    yield
    L.install()
    shutdown_engine_pool()


def context(candidates=0, conditions=(), pending=None):
    return s.UnderstandContext(
        session_id="s", trip_id="t1", pending_question=pending, candidate_ids=["c%d" % i for i in range(candidates)],
        conditions=[s.TripCondition(key=k, value=v, scope="trip", source="utterance", updated_at=NOW, version=1)
                    for k, v in conditions])


def question(kind="other", key=None, *choices):
    return s.PendingQuestion(question_id="q", kind=kind, condition_key=key,
                             choices=[s.QuestionChoice(value=v, label=v) for v in choices])


def claude(*args):
    return asyncio.run(ask(*args))


async def ask(mode, intent, slots, text, ctx=None):
    """Claude가 (의도, 슬롯)을 돌려준 것처럼 하고 Anthropic 갈래를 부른다. 시각 value는 말투로 적는다("세 시")."""
    ctx = ctx or context()
    if mode == "plain":
        answer = response(text=plain_text(intent, slots))
    else:
        answer = response(LS.to_llm_output(intent, slots, pending=ctx.pending_question))
    install(FakeClient(answer), output_setting=mode, output_mode=mode)
    return await L.understand_llm(text, ctx)


def cond(key, value=None, **flags):
    return dict({"key": key}, **({} if value is None else {"value": value}), **flags)


def conds(*items):
    return {"conditions": list(items)}


TIME_ASKED = question("condition_value", "arrive_by", "03:00", "15:00")

INVENTED = {
    # 장소
    "destination": (I.SET_DESTINATION, {"place": "부산"}, "거기로 좀 가자", {}),
    "start_place": (I.START_TRAVEL, {"place": "부산"}, "나들이 가 볼까", {}),
    "similar_place": (I.FIND_SIMILAR, {"place": "두물머리"}, "비슷한 데 또 없나", {}),
    "rest_place": (I.REQUEST_REST, {"place": "휴게소"}, "좀 쉬고 싶네", {}),
    "stop_place": (I.EDIT_PLAN, {"op": "add_stop", "place": "양평역"}, "거기도 넣을래", {}),
    "candidate_name": (I.SELECT_CANDIDATE, {"names": ["첨성대"]}, "괜찮은 걸로 골라 줘", {"candidates": 3}),
    "refused_name": (I.SELECT_CANDIDATE, {"names": ["공원"]}, "공원 말고 카페로 할게", {"candidates": 3}),
    "generic_place": (I.SET_DESTINATION, {"place": "볼 만한 데"}, "볼 만한 데로 가자", {}),
    # 시각
    "time": (I.SET_CONDITION, conds(cond("return_by", "여섯 시")), "일찍 돌아와야 해", {}),
    "other_time": (I.SET_DESTINATION, {"place": "양평", **conds(cond("arrive_by", "네 시"))}, "양평 세 시까지 갈래", {}),
    "wrong_time_key": (I.SET_DESTINATION, {"place": "양평", **conds(cond("return_by", "세 시"))}, "양평 세 시까지 갈래", {}),
    "time_left_out": (I.SET_DESTINATION, {"place": "양평"}, "양평 세 시까지 갈래", {}),
    "time_left_out_of_depart": (I.DEPART, {}, "세 시에 출발하자", {}),
    "answer_time": (I.ANSWER, {"value": "15:00"}, "네 시로 하자", {"pending": TIME_ASKED}),
    # 분
    "margin_minutes": (I.SET_MARGIN, {"margin": "more", "amount": 20}, "여유 좀 더 줘", {}),
    "other_minutes": (I.SET_MARGIN, {"margin": "more", "amount": 30}, "이십 분 여유 있게", {}),
    "rest_minutes": (I.REQUEST_REST, {"duration": "삼십 분"}, "좀 쉬고 싶네", {}),
    # 번호
    "rank": (I.SELECT_CANDIDATE, {"ranks": [1]}, "괜찮은 걸로 골라 줘", {"candidates": 3}),
    "refused_rank": (I.SELECT_CANDIDATE, {"ranks": [2]}, "2번 말고 3번이 낫겠다", {"candidates": 3}),
    "stop_rank": (I.EDIT_PLAN, {"op": "remove_stop", "rank": 2}, "세 번째 곳은 빼자", {}),
    "answer_rank": (I.ANSWER, {"value": "b"}, "세 번째 걸로 하지", {"pending": question("destination_choice", None, "a", "b", "c")}),
    # 조건
    "parking": (I.RECOMMEND, conds(cond("parking", "주차 가능")), "주말에 갈 만한 데", {}),
    "place_type": (I.RECOMMEND, conds(cond("place_type", "미술관")), "주말에 갈 만한 데", {}),
    "excluded_type": (I.SET_CONDITION, conds(cond("place_type", "전시")), "전시 말고 공원으로", {}),
    "not_a_type": (I.SET_CONDITION, conds(cond("place_type", "조용한 데")), "조용한 데로 하자", {}),
    "distance": (I.RECOMMEND, conds(cond("max_distance", "30분 이내")), "멀지 않은 데로 추천 좀", {}),
    "companions": (I.SET_CONDITION, conds(cond("companions", "아이랑")), "사람 적은 곳으로", {}),
    "crowd": (I.SET_CONDITION, conds(cond("crowd", "한적한 곳")), "사람 적은 곳으로", {}),
    "walking": (I.SET_CONDITION, conds(cond("walking", "걷기 싫어")), "사람 적은 곳으로", {}),
    "weather": (I.SET_CONDITION, conds(cond("weather", "비 오면")), "사람 적은 곳으로", {}),
    "hours": (I.SET_CONDITION, conds(cond("hours", "밤 10시")), "늦게까지 여는 곳으로", {}),
    "mood": (I.SET_CONDITION, conds(cond("mood", "휴식")), "아무거나 좋은데", {}),
    "saved_places": (I.RECOMMEND, conds(cond("saved_places", "exclude")), "주말에 갈 만한 데", {}),
    "destination_key": (I.SET_CONDITION, conds(cond("destination", "양평")), "양평 갈래", {}),
    "twice": (I.SET_CONDITION, conds(cond("crowd", "한적하고"), cond("crowd", "조용한")), "한적하고 조용한 데", {}),
    "one_of_two_times": (I.SET_CONDITION, conds(cond("return_by", "밤 아홉 시")), "오전 아홉 시나 밤 아홉 시까지 돌아올 거야", {}),
    "remove_unknown": (I.SET_CONDITION, conds(cond("parking", remove=True)), "사람 적은 곳으로", {}),
    "remove_other_word": (I.SET_CONDITION, conds(cond("parking", "주차", remove=True)), "그 조건은 빼 줘", {}),
    # 판정할 수 없는 조건: 담을 키가 없거나, 말했는데 알리지 않고 뺐다
    "no_key": (I.SET_CONDITION, conds(cond("other", "한식")), "점심은 한식으로 해줘", {}),
    "indoor": (I.RECOMMEND, conds(cond("place_type", "실내")), "실내 위주로 골라 봐", {}),
    "indoor_left_out": (I.RECOMMEND, {}, "실내 위주로 골라 봐", {}),
    # 그 밖의 글
    "memory": (I.REMEMBER, {"content": "창가 자리를 좋아함"}, "이거 좀 기억해", {}),
    "forget": (I.FORGET, {"content": "집 주소"}, "그거 좀 잊어", {}),
    "search": (I.UI_ACTION, {"action": "search_places", "text": "카페"}, "목록에서 좀 찾아봐", {}),
    "keep_attrs": (I.FIND_SIMILAR, {"keep_attrs": ["조용한"]}, "비슷한 데 또 없나", {}),
    "free_answer": (I.ANSWER, {"value": "공원"}, "둘 다요", {"pending": question()}),
    "ending_words": (I.START_TRAVEL, {}, "여행 모드 좀 꺼 줄래", {}),
}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("case", sorted(INVENTED))
def test_invented_values_ask_again(mode, case, caplog):
    intent, slots, text, extra = INVENTED[case]
    ctx = context(**extra)
    out = claude(mode, intent, slots_for(mode, intent, slots, ctx), text, ctx)
    assert out.intent.type == I.UNKNOWN and out.intent.slots == {}
    assert out.llm["failure"] == "llm_invalid_slots" and out.llm["failure"] in LLM_FAILURES
    [line] = [r.getMessage() for r in caplog.records if r.name == "nlu.llm"]
    assert line.startswith("LLM 되묻기: rejected:") and text not in caplog.text


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("case", sorted(INVENTED))
def test_invented_values_would_pass_without_the_checks(monkeypatch, mode, case):
    """위 응답은 모양만 보면 옳다: 막는 것은 이 검사뿐이다."""
    monkeypatch.setattr(L, "_ground", lambda *_a: None)
    intent, slots, text, extra = INVENTED[case]
    ctx = context(**extra)
    out = claude(mode, intent, slots_for(mode, intent, slots, ctx), text, ctx)
    assert out.intent.type == intent and "failure" not in out.llm


def slots_for(mode, intent, slots, ctx):
    """plain_text는 질문 문맥을 모른다: 보기의 value를 순번으로 미리 바꾼다."""
    if mode == "plain" and intent == I.ANSWER:
        return {"value": LS.choice_ordinal(slots["value"], ctx.pending_question)}
    return slots


@pytest.mark.parametrize("mode", MODES)
def test_set_condition_without_conditions_is_missing_required(mode):
    out = claude(mode, I.SET_CONDITION, {}, "조건 좀 바꿔 줘")
    assert out.intent.type == I.UNKNOWN and out.llm["failure"] == "llm_missing_required"


# --- 버리거나 고쳐서 받는 것 ---------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("intent,slots,text,extra,expected", [
    # 말하지 않은 범위는 버리고, 말한 범위는 채운다
    (I.SET_DESTINATION, {"place": "강릉", "area": "on_route"}, "강릉 갈 거야", {}, {"place": "강릉"}),
    (I.SET_DESTINATION, {"place": "강릉", "area": "on_route"}, "강릉 근처로 갈 거야", {},
     {"place": "강릉", "area": "near_destination"}),
    (I.SET_DESTINATION, {"place": "강릉 근처"}, "강릉 근처로 갈 거야", {}, {"place": "강릉", "area": "near_destination"}),
    # 말하지 않은 오전·오후는 버린다(정하는 일은 core). 말한 것은 그대로다
    (I.SET_DESTINATION, {"place": "양평", **conds(cond("arrive_by", "오후 세 시"))}, "양평 세 시까지 갈래", {},
     {"place": "양평", **conds(cond("arrive_by", "3:00", meridiem="none"))}),
    (I.SET_CONDITION, conds(cond("arrive_by", "밤 아홉 시"), cond("return_by", "아홉 시")),  # 오전·오후는 그 시각이 든 절에서
     "오전 아홉 시까지 도착하고 밤 아홉 시까지 돌아올 거야", {},
     conds(cond("arrive_by", "9:00", meridiem="am"), cond("return_by", "9:00", meridiem="pm"))),
    # 여유의 대상은 발화에서 읽는다
    (I.SET_MARGIN, {"margin": "less", "key": "return_by"}, "도착 여유는 필요 없어", {}, {"margin": "none", "key": "arrive_by"}),
    (I.SET_MARGIN, {"margin": "more", "amount": 20, "key": "return_by"}, "이십 분 여유 있게", {}, {"margin": "more", "amount": 20}),
    # 지시문의 예처럼 옮긴 주차("주차 가능")는 발화에 없는 표현이라 true로 둔다
    (I.RECOMMEND, conds(cond("parking", "주차 가능")), "주차되는 공원으로 추천 좀", {}, conds(cond("parking", True))),
    (I.SET_CONDITION, conds(cond("place_type", "서점이나 공방")), "서점이나 공방으로 하자", {},
     conds(cond("place_type", ["서점", "공방"]))),
    # 버린 시각이 지금 조건이면 그 조건을 고치는 말이다
    (I.SET_CONDITION, conds(cond("return_by", "여섯 시 반")), "여섯 시 말고 여섯 시 반까지",
     {"conditions": [("return_by", "18:00")]}, conds(cond("return_by", "6:30", meridiem="none"))),
    (I.SET_CONDITION, conds(cond("parking", remove=True)), "그 조건은 빼 줘", {"conditions": [("parking", True)]},
     conds(cond("parking", remove=True))),
])
def test_accepted_after_fitting(mode, intent, slots, text, extra, expected):
    out = claude(mode, intent, slots, text, context(**extra))
    assert "failure" not in out.llm and (out.intent.type, out.intent.slots) == (intent, expected)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("intent,slots,text,extra", [
    (I.SELECT_CANDIDATE, {"ranks": [3]}, "마지막 걸로 할래", {"candidates": 3}),
    (I.SELECT_CANDIDATE, {"ranks": [5]}, "5번이 좋겠는데", {"candidates": 3}),  # 범위 밖은 파이프라인이 목록을 다시 보게 한다
    (I.EDIT_PLAN, {"op": "remove_stop", "rank": 7}, "일곱 번째 곳은 빼자", {}),
    (I.REMEMBER, {"content": "세 시에 낮잠 자는 거"}, "세 시에 낮잠 자는 거 기억해", {}),  # 시각을 글에 담았다
    (I.SET_CONDITION, conds(cond("hours", "밤 10시")), "밤 10시까지 여는 곳만 해줘", {}),
    (I.RECOMMEND, conds(cond("saved_places", "exclude")), "찜 없이 추천 좀", {}),
    (I.SET_CONDITION, conds(cond("destination", unlimited=True)), "딱히 목적지는 없어", {}),
    (I.ANSWER, {"value": "15:00"}, "오후 세 시로 하자", {"pending": TIME_ASKED}),
    (I.ANSWER, {"value": "b"}, "두 번째 걸로 하지", {"pending": question("destination_choice", None, "a", "b", "c")}),
])
def test_right_answers_pass_unchanged(mode, intent, slots, text, extra):
    ctx = context(**extra)
    out = claude(mode, intent, slots_for(mode, intent, slots, ctx), text, ctx)
    assert "failure" not in out.llm and (out.intent.type, out.intent.slots) == (intent, slots)


# --- 골든셋: 기대 정답을 Claude 출력이라고 치고 통과시킨다 --------------------------------------

# 검사가 되묻는 항목과 이유 코드. 검사가 과한 것이 아니라 골든 정답이 이 규칙과 다르다(docs/doosh2311/nlu-llm.md).
GOLDEN_ASKED = {
    "U-012": "unsupported_condition",                                                 # 한식: 담을 조건 키가 없다
    "U-014": "time_not_spoken",                                                       # 어느 시각 조건인지 문맥에 없다
    "U-015": "in_or_out", "U-211": "in_or_out", "U-212": "in_or_out", "U-218": "in_or_out",  # 실내
}


@pytest.mark.parametrize("mode", MODES)
def test_golden_answers_pass_the_checks(mode, caplog):
    asked, changed = {}, []

    async def every():  # 이벤트 루프 하나로 돈다(문항마다 만들면 Windows 3.9에서 드물게 멈춘다)
        for item in load_golden():
            ctx, want = golden_ctx(item), item["expected"]
            intent = I(want["type"])
            caplog.clear()
            out = await ask(mode, intent, slots_for(mode, intent, want["slots"], ctx), item["text"], ctx)
            if "failure" in out.llm:
                asked[item["id"]] = caplog.records[-1].getMessage().rsplit(":", 1)[1]
            elif (out.intent.type, out.intent.slots) != (intent, want["slots"]):
                changed.append(item["id"])
            for alt in want.get("also") or []:  # 대안 정답(#79)도 같은 값으로 통과해야 한다. slots가 null이면 의도만 정한 것이다
                if alt["type"] == "unknown" or alt["slots"] is None:
                    continue
                other = I(alt["type"])
                out = await ask(mode, other, slots_for(mode, other, alt["slots"], ctx), item["text"], ctx)
                if "failure" in out.llm or (out.intent.type, out.intent.slots) != (other, alt["slots"]):
                    changed.append(item["id"] + " also")

    asyncio.run(every())
    assert asked == GOLDEN_ASKED and changed == []


# --- 파이프라인까지 ------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_rejected_answer_changes_nothing_and_is_counted(mode):
    core, _trip = fresh_core()
    answer = plain_text(I.SET_CONDITION, conds(cond("crowd", "한적한 곳")))
    install(FakeClient(response(text=answer) if mode == "plain" else response(
        LS.to_llm_output(I.SET_CONDITION, conds(cond("crowd", "한적한 곳"))))), output_setting=mode, output_mode=mode)
    run_turn(core, "사람 좀 적었으면 싶은데")
    metric = last_metric(core).payload
    assert metric["fallback_reason"] == "llm_invalid_slots" and metric["llm"]["failure"] == "llm_invalid_slots"
    assert "한적한" not in json.dumps(metric, ensure_ascii=False)
