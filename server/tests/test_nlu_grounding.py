"""LLM 출력과 발화 맞추기(장소 종류, 범위, 여유), 처음 코스로 되돌리기, 되묻는 이유 로그. 모두 가짜 응답이다."""

import asyncio
import json
import logging

import pytest

import schemas as s
from nlu import grounding, openai_client
from nlu.reverts import reverts_to_first
from test_nlu_llm import KEY, cond, ctx, envelope, fake, is_fallback, out, run, safe_env  # noqa: F401 (safe_env: 자동 fixture)

I = s.IntentType


def asked(condition_key):
    return s.PendingQuestion(question_id="q", kind="condition_value", condition_key=condition_key)


def kinds(*values):
    return [cond("place_type", v) for v in values]


# --- 실내·실외와 장소 종류가 아닌 말 ------------------------------------------------------


@pytest.mark.parametrize("text,value", [
    ("실내 위주로 골라 봐", "실내"), ("실내에서만 놀래", "실내에서만"), ("실외가 낫겠어", "실외"), ("야외로만 보여 줘", "야외"),
    ("실내 수영장으로 찾아 봐", "실내 수영장"), ("실내 수영장으로 찾아 봐", "수영장"), ("바깥이 낫겠어", "바깥"),
    ("한적한 데로 찾아 봐", "한적한"), ("한적한 데로 찾아 봐", "한적한 데로"), ("가까운 곳 보여 줘", "가까운 곳"),
])
@pytest.mark.parametrize("type_", ["recommend", "set_condition"])
def test_words_that_are_not_place_types_ask_again(monkeypatch, type_, text, value):
    fake(monkeypatch, out(type_, conditions=kinds(value)))
    assert is_fallback(run(text))


def test_indoor_wish_is_not_silently_dropped(monkeypatch):
    fake(monkeypatch, out("recommend"))
    assert is_fallback(run("실내 위주로 골라 봐"))


def test_place_name_with_indoor_is_still_a_destination(monkeypatch):
    fake(monkeypatch, out("set_destination", place="실내 빙상장"))
    assert run("실내 빙상장으로 가자").slots == {"place": "실내 빙상장"}
    fake(monkeypatch, out("set_destination", place="실내"))
    assert is_fallback(run("실내로 가자"))


# --- 장소 종류 여러 개 -------------------------------------------------------------------


@pytest.mark.parametrize("text,value,stored", [
    ("수목원이나 미술관으로 찾아 봐", "수목원이나 미술관으로", ["수목원", "미술관"]),
    ("서점이랑 찻집 위주로", "서점이랑 찻집", ["서점", "찻집"]),
    ("찻집하고 서점, 공방으로", "찻집하고 서점, 공방으로", ["찻집", "서점", "공방"]),
    ("섬과 해변 중에 골라", "섬과 해변", ["섬", "해변"]),
    ("서점도 좋고 공방도 좋아", ["서점도", "공방도"], ["서점", "공방"]),
    ("서점 또는 공방", "서점 또는 공방", ["서점", "공방"]),
    ("사우나나 온천으로", ["사우나나", "온천으로"], ["사우나", "온천"]),
    ("서점이랑 공방", ["서점", "공방"], ["서점", "공방"]),
    ("수목원으로 바꿀래", "수목원으로", "수목원"),
    ("찻집은 어때, 찾아 봐", ["찻집은"], "찻집"),
    ("한옥 카페로 찾아 봐", "한옥 카페로", "한옥 카페"),
    ("등대 말고 해변이나 공방", ["해변", "공방"], ["해변", "공방"]),
])
def test_place_types_lose_particles_and_split(monkeypatch, text, value, stored):
    """한 개면 글자, 둘 이상이면 목록. 조사는 떼고 순서는 말한 대로다."""
    fake(monkeypatch, out("recommend", conditions=kinds(value)))
    assert run(text).slots == {"conditions": [{"key": "place_type", "value": stored}]}


@pytest.mark.parametrize("word", ["산책로", "도로", "사우나", "물놀이", "한옥마을", "번화가", "무인도", "콘도", "한과", "공원"])
def test_words_ending_like_particles_are_kept(word):
    assert grounding.place_kinds(word) == [word]
    assert grounding.place_kinds(word + " 서점") == [word + " 서점"]


@pytest.mark.parametrize("text,value", [
    ("등대 말고 해변으로", ["등대", "해변"]), ("서점은 빼고 찾아 봐", "서점"), ("서점은 싫어", ["서점"]),
    ("서점으로 찾아 봐", ["서점", "미술관"]), ("서점으로 찾아 봐", []),
])
def test_excluded_or_unspoken_place_types_ask_again(monkeypatch, text, value):
    fake(monkeypatch, out("recommend", conditions=kinds(value)))
    assert is_fallback(run(text))


def test_list_is_only_for_place_type(monkeypatch):
    fake(monkeypatch, out("recommend", conditions=[cond("companions", ["부모님"])]))
    assert is_fallback(run("부모님이랑 갈 데 찾아 봐"))


def test_engine_accepts_both_shapes():
    """저장한 모양을 실제 엔진이 읽는다: 하나는 글자, 둘 이상은 목록."""
    from datetime import datetime, timezone

    from travel.engine.conditions import check
    from travel.engine.schemas import CheckTarget, EngineSnapshot, PlaceInfo, TripCondition

    now = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
    place = PlaceInfo.model_construct(place_id="p", category="카페", tags=[])
    for value, state in (("카페", "met"), (["서점", "카페"], "met"), (["서점", "공방"], "violated")):
        snapshot = EngineSnapshot.model_construct(now=now, basis_clock="sim", weather=[], conditions=[
            TripCondition.model_construct(key="place_type", value=value, source="utterance", version=1,
                                          stated_unlimited=False)])
        [result] = check(CheckTarget.model_construct(place=place), snapshot)
        assert result.state == state


# --- 목적지, 범위, 시각 ------------------------------------------------------------------

BY_FOUR = [cond("arrive_by", "4:00")]
FOUR = [{"key": "arrive_by", "value": "4:00", "meridiem": "none"}]


@pytest.mark.parametrize("text,slots,expected", [
    ("강릉 가는 길로 네 시까지 갈 거야", dict(place="강릉", area="on_route", conditions=BY_FOUR),
     {"place": "강릉", "area": "on_route", "conditions": FOUR}),
    ("강릉 근처로 네 시까지 갈 거야", dict(place="강릉", area="near_destination", conditions=BY_FOUR),
     {"place": "강릉", "area": "near_destination", "conditions": FOUR}),
    # 같은 뜻인데 모양이 조금 다른 응답
    ("강릉 근처로 네 시까지 갈 거야", dict(place="강릉 근처", conditions=BY_FOUR),
     {"place": "강릉", "area": "near_destination", "conditions": FOUR}),
    ("강릉 가는 길로 네 시까지 갈 거야", dict(place="강릉", area="on_route", key="arrive_by", conditions=BY_FOUR),
     {"place": "강릉", "area": "on_route", "conditions": FOUR}),
    ("강릉 가는 길로 네 시까지 갈 거야", dict(place="강릉", unsupported=["가는 길로"], conditions=BY_FOUR),
     {"place": "강릉", "area": "on_route", "conditions": FOUR}),
    ("강릉 가는 길로 네 시까지 갈 거야", dict(place="강릉", conditions=BY_FOUR),
     {"place": "강릉", "area": "on_route", "conditions": FOUR}),
    ("강릉으로 갈 거야", dict(place="강릉으로"), {"place": "강릉"}),
])
def test_destination_with_area_and_time(monkeypatch, text, slots, expected):
    fake(monkeypatch, out("set_destination", **slots))
    intent = run(text)
    assert (intent.type, intent.slots) == (I.SET_DESTINATION, expected)
    s.validate_slots(intent)


@pytest.mark.parametrize("area", ["both", "on_route", "near_destination"])
def test_unspoken_area_is_dropped(monkeypatch, area):
    fake(monkeypatch, out("set_destination", place="강릉", area=area))
    assert run("강릉 갈 거야").slots == {"place": "강릉"}


def test_area_must_match_the_spoken_one(monkeypatch):
    fake(monkeypatch, out("set_destination", place="강릉", area="on_route"))
    assert run("강릉 주변으로 갈 거야").slots == {"place": "강릉", "area": "near_destination"}


@pytest.mark.parametrize("slots", [
    dict(place="강릉", area="on_route"),                                              # 시각을 뺐다
    dict(place="강릉", area="on_route", conditions=[cond("arrive_by", "5:00")]),     # 말하지 않은 시각
    dict(place="강릉", area="on_route", conditions=[cond("return_by", "4:00")]),     # 다른 시각 조건
    dict(place="강릉", area="on_route", conditions=BY_FOUR, unsupported=["조용한"]),
    dict(place="강릉", conditions=BY_FOUR, reason="가는 길"),
])
def test_destination_errors_still_ask_again(monkeypatch, slots):
    fake(monkeypatch, out("set_destination", **slots))
    assert is_fallback(run("강릉 가는 길로 네 시까지 조용한 데로 갈 거야"))


# --- 이동 중에 들를 곳 -------------------------------------------------------------------


@pytest.mark.parametrize("slots", [
    {}, dict(area="on_route"), dict(area="on_route", place="들를 만한 데"), dict(unsupported=["가는 길에 들를 만한 데"]),
    dict(area="on_route", place="강릉"),
])
def test_stop_on_the_way_is_a_recommendation(monkeypatch, slots):
    """계약의 recommend에는 범위 칸이 없어 범위는 빼고 넘긴다. 지금 목적지를 다시 말한 것도 뺀다."""
    fake(monkeypatch, out("recommend", **slots))
    intent = run("강릉 가는 길에 들를 만한 데 있나 찾아봐", ctx(conditions=[("destination", {"name": "강릉"})]))
    assert (intent.type, intent.slots) == (I.RECOMMEND, {})


def test_new_place_in_a_recommendation_is_not_dropped_silently(monkeypatch):
    fake(monkeypatch, out("recommend", area="on_route", place="강릉"))
    assert is_fallback(run("강릉 가는 길에 들를 만한 데 있나 찾아봐"))


# --- 여유 ------------------------------------------------------------------------------


@pytest.mark.parametrize("text,pending,answer,expected", [
    ("도착 여유는 필요 없어", None, dict(margin="less", key="return_by"), dict(margin="none", key="arrive_by")),
    ("집에 가는 건 여유 안 둬도 돼", None, dict(margin="less"), dict(margin="none", key="return_by")),
    ("귀가는 좀 넉넉하게", None, dict(margin="more"), dict(margin="more", key="return_by")),
    ("좀 빡빡해도 상관없어", None, dict(margin="less", key="return_by"), dict(margin="less")),   # 대상을 말하지 않았다
    ("좀 빡빡해도 상관없어", "arrive_by", dict(margin="less"), dict(margin="less", key="arrive_by")),
    ("여유는 십오 분 줘", "return_by", dict(margin="more", amount=15), dict(margin="more", amount=15, key="return_by")),
    ("여유 없이는 불안해, 늘려 줘", None, dict(margin="more"), dict(margin="more")),
    ("여유가 없어서 걱정이니 늘려 줘", None, dict(margin="more"), dict(margin="more")),
])
def test_margin_amount_and_target(monkeypatch, text, pending, answer, expected):
    fake(monkeypatch, out("set_margin", **answer))
    intent = run(text, ctx(pending=asked(pending) if pending else None))
    assert (intent.type, intent.slots) == (I.SET_MARGIN, expected)
    s.validate_slots(intent)


@pytest.mark.parametrize("text,answer", [
    ("도착 여유는 필요 없어", dict(margin="more")), ("여유 십 분은 없애도 돼", dict(margin="none", amount=10)),
    ("도착도 귀가도 여유 없이", dict(margin="none", key="arrive_by")),
])
def test_contradicting_margin_asks_again(monkeypatch, text, answer):
    fake(monkeypatch, out("set_margin", **answer))
    assert is_fallback(run(text))


# --- 처음 코스로 되돌리기(규칙) ------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "처음 코스로 되돌려 줘", "맨 처음 일정으로 돌아가자", "그냥 처음에 짰던 코스로 다시 바꿔 주세요", "처음 계획대로 할래요",
    "최초 일정으로 돌려놔", "처음으로 되돌려 줘", "처음 짠 대로 되돌려 줘", "처음 코스로 바꿔 줄래?", "아니 처음 세웠던 계획으로 가자",
])
def test_clear_first_course_reverts(text):
    """LLM 없이 처리한다(키를 쓰지 않고, 부르면 safe_env가 실패시킨다)."""
    intent = run(text)
    assert (intent.type, intent.slots, intent.source) == (I.REVERT, {"which": "first"}, "rule")


@pytest.mark.parametrize("text", [
    "처음 코스로 되돌리지 마", "처음 코스로 안 돌아갈래", "처음 코스로 돌아가?", "처음 코스 뭐였지", "처음부터 다시 하자",
    "처음 걸로 할래", "처음으로 돌아가자", "원래 코스로 되돌려 줘", "처음 코스 말고 두 번째로 하자", "처음 코스로 가면 몇 시야",
    "처음 코스로 바꾸면 안 돼", "처음 추천한 카페로 가자", "", "네", "이전 코스로 돌아가자",
])
def test_other_words_are_not_first_course(text):
    assert reverts_to_first(text) is False


def test_first_course_is_never_an_approval():
    pending = s.PendingQuestion(question_id="q", kind="approve_proposal", proposal_id="p1")
    assert run("처음 코스로 되돌려 줘", ctx(pending=pending)).type == I.REVERT


# --- 되묻는 이유 -------------------------------------------------------------------------

SECRET = "강릉 비밀 장소로 네 시까지 갈 거야"


def reasons(caplog):
    return [r.getMessage().split(": ", 1)[1] for r in caplog.records if r.name == "nlu.llm"]


@pytest.mark.parametrize("answer,code", [
    (out("unknown"), "model_unknown"),
    (out("approve"), "rejected:invalid_output"),
    (out("set_destination", place="속초"), "rejected:time_ignored"),
    (out("set_destination", place="강릉", conditions=BY_FOUR, duration="오래"), "rejected:slot_not_allowed"),
    (out("set_destination", place="속초", conditions=BY_FOUR), "rejected:value_not_spoken"),
])
def test_reason_tells_the_model_from_the_validation(monkeypatch, caplog, answer, code):
    fake(monkeypatch, answer)
    assert is_fallback(run(SECRET))
    assert reasons(caplog) == [code]  # 서버 기본 로그 수준(WARNING)에서 보인다
    assert "강릉" not in caplog.text and "속초" not in caplog.text and KEY not in caplog.text


@pytest.mark.parametrize("error,code", [
    (openai_client.LLMError("timeout"), "timeout"), (asyncio.TimeoutError(), "timeout"),
    (openai_client.LLMError("http_429"), "http_429"), (openai_client.LLMError("network"), "network"),
    (ValueError(SECRET + KEY), "error:ValueError"),
])
def test_reason_tells_call_failures_apart(monkeypatch, caplog, error, code):
    def broken(*_args):
        raise error

    monkeypatch.setattr(openai_client, "_post", broken)
    assert is_fallback(run(SECRET))
    assert reasons(caplog) == [code]
    assert "강릉" not in caplog.text and KEY not in caplog.text


@pytest.mark.parametrize("raw,code", [
    (b"<html>" + SECRET.encode(), "bad_response"), (b"[]", "bad_response"),
    (json.dumps({"status": "incomplete"}).encode(), "incomplete"),
    (json.dumps({"status": "completed"}).encode(), "no_output"),
    (envelope(SECRET), "rejected:invalid_output"),
])
def test_reason_of_bad_responses(monkeypatch, caplog, raw, code):
    monkeypatch.setattr(openai_client, "_post", lambda *_a: raw)
    assert is_fallback(run(SECRET))
    assert reasons(caplog) == [code] and "강릉" not in caplog.text


def test_reason_when_nothing_is_called(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    run("갈 데 좀 찾아 봐 " * 60)
    monkeypatch.delenv(openai_client.KEY_ENV)
    run(SECRET)
    assert reasons(caplog) == ["not_called:too_long", "not_called:no_key"]
