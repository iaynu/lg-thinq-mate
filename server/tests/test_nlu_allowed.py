"""코드가 옳은 값을 막지 않는지, 틀린 값은 계속 막는지. LLM은 늘 정해 준 답만 내는 가짜다."""

import itertools

import pytest

import schemas as s
from nlu import grounding, llm
from nlu.modes import asks_daily_mode
from nlu.times import says_arrival, says_return
from test_nlu_llm import cond, ctx, fake, is_fallback, out, run, safe_env  # noqa: F401 (safe_env: 자동 fixture)

I = s.IntentType


def by(**times):
    return [cond(k, v) for k, v in times.items()]


def plain(**times):
    return [{"key": k, "value": v} for k, v in times.items()]


# --- 1. 여행 시작: 놀러 나가기와 모드 나가기 -------------------------------------------------


@pytest.mark.parametrize("text,place", [
    ("소풍 나가자", None), ("드라이브 좀 나가 볼까", None), ("애들 데리고 놀러 나갈래", None), ("바람 쐬러 나가고 싶어", None),
    ("밖으로 잠깐 나가자", None), ("단풍 보러 같이 나갈까", None), ("산책이나 나가자", None), ("놀러 나갔다가 집에 오자", None),
    ("강릉으로 나가자", "강릉"), ("속초 말고 강릉으로 놀러 가자", "강릉"), ("땅끝마을로 놀러 가자", "땅끝마을"),
    ("준비 다 됐어 출발하자", None), ("요즘 일상이 답답해, 놀러 가자", None), ("집에 있기 답답해 놀러 가자", None),
    ("강릉 갔다가 집에 오자", "강릉"), ("할머니 집으로 놀러 가자", "할머니 집"),
])
def test_going_out_starts_a_trip(monkeypatch, text, place):
    fake(monkeypatch, out("start_travel", place=place))
    intent = run(text)
    assert (intent.type, intent.slots) == (I.START_TRAVEL, {"place": place} if place else {})


@pytest.mark.parametrize("text,place", [
    ("여행 모드 나갈래", None), ("여행 모드에서 나가 줘", None), ("여행에서 나가자", None), ("나들이에서 나갈래", None),
    ("나들이 모드 나가자", None), ("이제 나가자", None), ("메인 화면으로 나가자", None), ("여행 모드로 놀러 나가는 거 취소", None),
    ("여행 모드 나가고 놀러 나가자", None), ("놀러 나가지 말자", None), ("놀러 나가기 싫어", None), ("놀러 안 나갈래", None),
    ("산책은 나중에 나가자", None), ("드라이브 못 나가", None), ("강릉으로 안 나갈래", "강릉"), ("강릉 말고", "강릉"),
    ("강릉 여행 끝내자", "강릉"), ("일상 모드로 나가자", None), ("놀러 나왔는데 이제 끝내자", None), ("강릉 잘 갔다 왔으니 집에 가자", "강릉"),
    ("놀러 가고 싶지 않은데", None), ("여행 끝내자", None), ("여행 모드 꺼", None),
])
def test_leaving_never_starts_a_trip(monkeypatch, text, place):
    fake(monkeypatch, out("start_travel", place=place, confidence=1.0))
    assert run(text).type != I.START_TRAVEL


# --- 2. 순서로 말한 후보 -------------------------------------------------------------------


@pytest.mark.parametrize("text,ranks", [
    ("맨 위 걸로 할래", [1]), ("제일 앞에 있는 데로 가자", [1]), ("처음 거로 해 줘", [1]), ("처음 말해 준 데가 좋겠어", [1]),
    ("제일 처음에 나온 곳으로", [1]), ("첫 후보로 가 볼래", [1]), ("첫째 거로", [1]), ("1순위로 가자", [1]), ("일 번이 좋겠는데", [1]),
    ("맨 아래 거로 할까 봐", [4]), ("맨 위랑 마지막 거", [1, 4]), ("1이랑 3번으로 짜 줘", [1, 3]), ("셋째로 나온 거", [3]),
    ("위에 두 곳으로 짜 봐", [1, 2]), ("전부 넣어 줘", [1, 2, 3, 4]), ("넷 다 가 보자", [1, 2, 3, 4]),
])
def test_order_words_are_ranks(monkeypatch, text, ranks):
    fake(monkeypatch, out("select_candidate", ranks=ranks))
    intent = run(text, ctx(candidates=4))
    assert (intent.type, intent.slots) == (I.SELECT_CANDIDATE, {"ranks": ranks})


@pytest.mark.parametrize("text,ranks", [
    ("처음 걸로 되돌려 놓을래", [1]), ("처음 거로 바꾸면 어때", [1]), ("처음 일정이 나았어", [1]), ("원래 처음 걸로", [1]),
    ("처음 가 보는 데로 할래", [1]), ("처음부터 다시 골라 봐", [1]), ("첫눈 볼 만한 데로", [1]), ("맨 앞자리로 예약할래", [1]),
    ("이번 걸로 할래", [2]), ("처음 거로 해 줘", [2]), ("맨 위 걸로 할래", [1, 2]), ("전부 넣어 줘", [1, 2]), ("둘 다 좋아 보여", [1, 2, 3, 4]),
    ("둘 다 좋아 보여", [1, 2]), ("괜찮은 데로 골라", [1]),
])
def test_unclear_or_different_ranks_ask_again(monkeypatch, text, ranks):
    fake(monkeypatch, out("select_candidate", ranks=ranks))
    assert is_fallback(run(text, ctx(candidates=4)))


def test_order_words_respect_the_list(monkeypatch):
    fake(monkeypatch, out("select_candidate", ranks=[1]))
    assert run("맨 위 걸로 할래", ctx()).clarify_question_id == "clarify.no_candidates"
    fake(monkeypatch, out("select_candidate", ranks=[1, 2, 3]))
    assert run("위에 세 곳으로 짜 봐", ctx(candidates=2)).clarify_question_id == "clarify.rank_out_of_range"
    fake(monkeypatch, out("select_candidate", ranks=[1, 2]))
    assert run("둘 다 좋아 보여", ctx(candidates=2)).slots == {"ranks": [1, 2]}


@pytest.mark.parametrize("text", [
    "전부 별로야", "모두 싫어", "넷 다 마음에 안 들어", "전부 다 필요 없어", "싫어 전부", "별로야, 전부 다시 골라 줘", "모두 넣지 마", "전부 빼 줘",
    "전부 말고", "다 넣는 건 안 할래", "전부는 못 가", "모두 취소해", "전부 됐어", "아니 전부 싫어", "전부 좋지는 않아", "2번 빼고 전부",
])
def test_refusing_all_never_selects_all(monkeypatch, text):
    fake(monkeypatch, out("select_candidate", ranks=[1, 2, 3, 4]))
    assert run(text, ctx(candidates=4)).type != I.SELECT_CANDIDATE


@pytest.mark.parametrize("text,right,wrong", [
    ("2번 말고 3번", [3], [2]), ("2번 말고 3번", [3], [2, 3]), ("2번은 빼고 1번이랑 3번으로", [1, 3], [1, 2, 3]),
    ("3번으로 하고 2번은 빼 줘", [3], [2]), ("3번이 좋아 2번은 별로야", [3], [2]), ("2번은 별로고 3번", [3], [2]),
    ("3번으로, 2번은 싫어", [3], [2]), ("1번하고 2번은 빼고 3번으로", [3], [1]), ("맨 위 거 말고 마지막 거", [4], [1]),
    ("마지막 거 말고 첫 번째로", [1], [4]), ("2번 빼고 전부 넣어 줘", [1, 3, 4], [1, 2, 3, 4]), ("2번이 아니라 3번", [3], [2]),
    ("전부 말고 2번만", [2], [1, 2, 3, 4]), ("아니, 3번으로 할게", [3], [2]), ("싫어, 3번으로 할래", [3], [1]),
    ("1, 3번으로 할게 2번은 안 갈래", [1, 3], [2]), ("2번은 넣지 말고 4번 넣어", [4], [2]), ("1번 아니면 2번으로", [1], [3]),
])
def test_only_the_refused_rank_is_blocked(monkeypatch, text, right, wrong):
    fake(monkeypatch, out("select_candidate", ranks=right))
    assert run(text, ctx(candidates=4)).slots == {"ranks": right}
    fake(monkeypatch, out("select_candidate", ranks=wrong))
    assert is_fallback(run(text, ctx(candidates=4)))


@pytest.mark.parametrize("text", ["2번은 별로야", "별로야 2번은", "2번 싫어", "2번은 필요 없어", "2번만 아니면 돼", "2번 안 갈래"])
def test_a_refused_rank_is_not_selected(monkeypatch, text):
    fake(monkeypatch, out("select_candidate", ranks=[2]))
    assert is_fallback(run(text, ctx(candidates=4)))


# --- 3. 일상 모드 -------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "일상 모드로 돌아가자", "이제 일상 모드로 돌아갈래요", "그럼 다시 일상 모드로 전환해 줘", "일상 모드로 복귀", "일상으로 돌아가자",
    "일상 모드로 바꿔 줄래?", "일상 모드로 넘어가자", "일상 모드 켜 주세요", "여행 모드 끄고 일상 모드로 가자", "일상 모드", "일상 모드로",
])
@pytest.mark.parametrize("pending", [None, s.PendingQuestion(question_id="q", kind="approve_proposal", proposal_id="p")])
def test_back_to_daily_mode(text, pending):
    """LLM 없이 정한다(부르면 safe_env가 막는다)."""
    intent = run(text, ctx(pending=pending))
    assert (intent.type, intent.slots, intent.source) == (I.SET_MODE, {"mode": "daily"}, "rule")
    s.validate_slots(intent)


@pytest.mark.parametrize("text", [
    "일상 모드로 돌아가지 말자", "일상 모드로 안 돌아갈래", "일상 모드로 돌아가?", "일상 모드로 돌아갈까?", "일상 모드로 돌아갈까", "일상 모드가 뭐야",
    "일상 모드 말고", "일상 모드 싫어", "여행 끝내고 일상 모드로 가자", "일상 모드로 바꾸고 추천해 줘", "일상으로 가자", "일상으로",
    "여행 모드로 돌아가자", "케어 모드로 돌아가자", "집으로 돌아가자", "여행 종료해 줘", "나중에 일상 모드로 바꿔 줘", "",
])
def test_other_words_do_not_change_the_mode(monkeypatch, text):
    assert asks_daily_mode(text) is False
    fake(monkeypatch, out("set_mode", confidence=1.0))
    assert run(text).type != I.SET_MODE


def test_ending_a_trip_is_still_its_own_rule():
    assert run("여행 끝내줘").type == I.END_TRIP
    assert I.SET_MODE not in llm.LLM_INTENTS and "set_mode" not in llm.output_schema()["properties"]["intent"]["enum"]


# --- 4. 귀가와 도착 ------------------------------------------------------------------------


@pytest.mark.parametrize("text,home,arrival", [
    ("집에 도착", True, False), ("집 도착", True, False), ("우리 집에 무사히 도착", True, False), ("집까지 늦게 도착", True, False),
    ("집에 저녁 여덟 시까지 도착", True, False), ("귀가 도착", True, False), ("집에 돌아와서 도착", True, False),
    ("맛집에 도착", False, True), ("빵집으로 가서", False, False), ("도착", False, True), ("집에서 출발해 도착", False, True),
    ("집에 여유 있게 도착하고 싶어", True, False), ("집에 여유 십 분 두고 도착", True, False), ("집에는 여유 없이 도착", True, False),
    ("집에 여유 시간 좀 더 갖고 도착", True, False), ("집에 여유 있게 가게 강릉 도착", True, True),
    ("집에 여유 있게 가고 강릉에는 일찍 도착", True, True), ("맛집에 여유 있게 도착", False, True),
    ("집에 있기 싫어", False, False), ("강릉 도착하고 집에 도착", True, True), ("도착도 귀가도", True, True),
])
def test_arriving_home_is_returning(text, home, arrival):
    assert (says_return(text), says_arrival(text)) == (home, arrival)


@pytest.mark.parametrize("text,answer,expected", [
    ("집에 도착할 때 여유 좀 더 줘", dict(margin="more"), dict(margin="more", key="return_by")),
    ("집 도착은 여유 없어도 돼", dict(margin="none", key="arrive_by"), dict(margin="none", key="return_by")),
    ("집에 늦게 도착해도 되니까 빠듯하게", dict(margin="less"), dict(margin="less", key="return_by")),
    ("집에 여유 있게 도착하고 싶어", dict(margin="more", key="arrive_by"), dict(margin="more", key="return_by")),
    ("집에 여유 십 분 두고 도착하자", dict(margin="more", amount=10), dict(margin="more", amount=10, key="return_by")),
    ("맛집에 여유 있게 도착하고 싶어", dict(margin="more", key="return_by"), dict(margin="more", key="arrive_by")),
    ("맛집에 도착할 때 여유 십 분 줘", dict(margin="more", amount=10), dict(margin="more", amount=10, key="arrive_by")),
])
def test_margin_for_arriving_home(monkeypatch, text, answer, expected):
    fake(monkeypatch, out("set_margin", **answer))
    assert run(text).slots == expected


@pytest.mark.parametrize("text", ["강릉 도착이랑 집에 도착 둘 다 여유 있게", "도착도 귀가도 넉넉하게", "강릉에도 집에도 여유 있게 도착하고 귀가하자", "도착해서 집에 갈 때까지 여유 있게"])
def test_margin_for_both_still_asks_again(monkeypatch, text):
    fake(monkeypatch, out("set_margin", margin="more", key="return_by"))
    assert is_fallback(run(text))


@pytest.mark.parametrize("text,type_,place,key", [
    ("집에 네 시까지는 꼭 도착하게 짜 봐", "set_condition", None, "return_by"),
    ("네 시까지 복귀하게 짜 봐", "set_condition", None, "return_by"),
    ("맛집에 네 시까지 도착하게 짜 봐", "set_condition", None, "arrive_by"),
    ("할머니 집에 네 시까지 갈 거야", "set_destination", "할머니 집", "arrive_by"),
    ("강릉에 네 시까지 도착해서 놀다가 집에 갈 거야", "set_destination", "강릉", "arrive_by"),
    ("강릉 갔다가 네 시까지 집에 도착할 거야", "set_destination", "강릉", "return_by"),
    ("강릉 갈 건데, 네 시까지는 집에 와야 해", "set_destination", "강릉", "return_by"),
])
def test_time_key_follows_its_own_clause(monkeypatch, text, type_, place, key):
    other = {"return_by": "arrive_by", "arrive_by": "return_by"}[key]
    fake(monkeypatch, out(type_, place=place, conditions=by(**{key: "16:00"})))
    assert run(text).slots["conditions"] == plain(**{key: "16:00"})
    fake(monkeypatch, out(type_, place=place, conditions=by(**{other: "16:00"})))
    assert is_fallback(run(text))


def test_time_only_sentences_about_home():
    """시각만 말한 문장은 규칙이 같은 기준으로 정한다."""
    for text in ("여섯 시까지 집 도착", "집까지 여섯 시", "여섯 시까지 복귀", "세 시까지집에"):
        intent = run(text)
        assert intent.source == "rule" and intent.slots["conditions"][0]["key"] == "return_by"


def test_home_is_not_a_destination(monkeypatch):
    fake(monkeypatch, out("set_destination", place="집"))
    assert is_fallback(run("집으로 가자"))


# --- 훑어서 찾은 것 ------------------------------------------------------------------------


def test_parking_in_other_words(monkeypatch):
    fake(monkeypatch, out("recommend", conditions=[cond("parking", True)]))
    for text in ("차 댈 만한 데로 찾아 봐", "차를 세울 수 있는 곳으로"):
        assert run(text).slots == {"conditions": [{"key": "parking", "value": True}]}
    assert is_fallback(run("차로 갈 만한 데로 찾아 봐"))


def test_indifference_to_indoor_is_not_a_condition(monkeypatch):
    fake(monkeypatch, out("recommend"))
    assert run("실내든 야외든 상관없으니 찾아 봐").type == I.RECOMMEND
    assert is_fallback(run("실내로 찾아 봐, 거리는 상관없어"))


EITHER = ["실내든 야외든 상관없어", "실내나 실외나 상관없으니 찾아 봐", "실내 야외 상관없이 찾아 봐", "실내외 구분은 상관없어",
          "야외여도 상관없어", "실내든 야외든 다 상관없어"]
ONE_SIDE = ["실내가 좋아 야외는 상관없고", "야외만 아니면 상관없어", "실내면 좋겠어 거리는 상관없어", "실내만 되면 나머지는 상관없어",
            "야외는 상관없고 실내로", "실내든 야외든 상관없는데 실내가 더 좋아", "실내든 야외든 상관없는 건 아니야", "실내, 야외는 상관없어"]


@pytest.mark.parametrize("type_", ["recommend", "set_condition"])
@pytest.mark.parametrize("text", EITHER + ONE_SIDE)
def test_indoor_or_outdoor_is_never_a_place_type(monkeypatch, type_, text):
    """상관없다는 말이 함께 나와도 값 자체를 버린다."""
    for side in ("실내", "야외", "실외"):
        for value in (side, side + "든", side + "가", side + "는", [side], ["실내", "야외"]):
            fake(monkeypatch, out(type_, conditions=[cond("place_type", value)]))
            assert is_fallback(run(text))


def test_indoor_inside_a_list_or_with_a_generic_word(monkeypatch):
    for value in (["서점", "실내"], "실내 서점", "실내 곳", "실내인 곳", "서점이나 실내"):
        fake(monkeypatch, out("recommend", conditions=[cond("place_type", value)]))
        assert is_fallback(run("실내든 야외든 상관없으니 서점이나 실내 곳, 실내 서점, 실내인 곳"))
        assert grounding.place_kinds(value if isinstance(value, str) else value[1]) == []


@pytest.mark.parametrize("text", EITHER)
def test_either_way_goes_on_without_a_condition(monkeypatch, text):
    fake(monkeypatch, out("recommend"))
    intent = run(text)
    assert (intent.type, intent.slots) == (I.RECOMMEND, {})


@pytest.mark.parametrize("text", ONE_SIDE)
def test_wanting_one_side_asks_again_even_if_the_model_drops_it(monkeypatch, text):
    fake(monkeypatch, out("recommend"))
    assert is_fallback(run(text))


def test_repeated_known_time_is_fine_but_a_new_one_is_not(monkeypatch):
    fake(monkeypatch, out("set_margin", margin="none"))
    text, known = "여섯 시 귀가인데 여유 없어도 돼", [("return_by", "18:00")]
    assert run(text, ctx(conditions=known)).slots == {"margin": "none", "key": "return_by"}
    for conditions in ([], [("return_by", "19:00")], [("arrive_by", "18:00")]):
        assert is_fallback(run(text, ctx(conditions=conditions)))


@pytest.mark.parametrize("type_,place,text", [
    ("start_travel", "강릉", "강릉 근처로 놀러 가자"), ("request_rest", "휴게소", "가는 길에 휴게소에서 쉬자"),
])
def test_area_without_a_slot_does_not_block_the_intent(monkeypatch, type_, place, text):
    for area, spoken in itertools.product((None, "on_route", "near_destination"), (place,)):
        fake(monkeypatch, out(type_, place=spoken, area=area))
        intent = run(text)
        assert (intent.type.value, intent.slots) == (type_, {"place": place})


@pytest.mark.parametrize("word", ["레스토랑", "화랑", "기와", "떡볶이", "마리나"])
def test_more_words_ending_like_particles(word):
    assert grounding.place_kinds(word + " 거리") == [word + " 거리"] and grounding.place_kinds(word) == [word]


def test_place_name_ending_like_an_adjective(monkeypatch):
    fake(monkeypatch, out("set_destination", place="남한"))
    assert run("남한 일주 갈래").slots == {"place": "남한"}


def test_long_repetitive_speech_is_read_quickly():
    """보낼 수 있는 길이(300자)의 반복된 말에서도 검사가 느려지지 않는다."""
    import time

    started = time.perf_counter()
    for unit in ("까지", "늦게 ", "쯤게히", "이제그냥", "여행모드끄고", "놀러", "좀 ", "처음 ", "강릉 말고 ", "귀가", "집에 ",
                 "여유 ", "십 ", "2번 말고 ", "1번하고 ", "전부 ", "싫고 ", "실내든 야외든 ", "실내 ", "안 "):
        for head in ("", "집에 ", "나들이 "):
            text = (head + unit * 150)[:300]
            says_arrival(text), says_return(text), asks_daily_mode(text)
            grounding.refuses_to_start(text, "강릉"), grounding.spoken_ranks(text, 5), grounding.says_in_or_out(text, None)
            grounding.ranks_are_spoken([1, 2], text, 2), grounding.place_kinds(text)
    assert time.perf_counter() - started < 2
