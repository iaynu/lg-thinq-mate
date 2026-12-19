"""명세 16문장의 음성 인식 표기 변형(발표 전 안정화 2026-12-17, docs/iaynu/spec-phrase-variants.md).

변형도 명세 문장과 같은 문맥에서 같은 의도·슬롯으로 읽힌다(규칙, 확신도 1.0). 닫힌 문구라 남는 말이 붙으면 규칙이
아니고, 승인·거절·답 문장은 그 질문·변경안이 없으면 승인·거절·답이 되지 않는다. LLM은 꺼져 있다.
"""

import asyncio

import pytest

import schemas as s
from nlu import mode_phrases, spec_phrases
from nlu.normalize import normalize, variants
from nlu.replies import is_question
from nlu.understand import understand
from test_spec_flow import APPROVE_Q, EXPECTED, SPEC_16, USER, spec_ctx

# 명세 문장 번호(SPEC_16의 0부터) → 음성 인식이 흔히 내는 표기. 표는 docs/iaynu/spec-phrase-variants.md와 같다.
VARIANTS = {
    0: ["오늘 둘이서 가볍게 다녀올까?", "오늘은 둘이 가볍게 다녀올까", "오늘은 둘이서 가볍게 다녀 올까요?"],
    1: ["저기 좋아 여행 후보에 넣어 줘", "아 저기 좋다 여행 후보에 넣어줘", "아, 저기 좋아. 여행 후보로 넣어 줘.",
        "여행 후보에 넣어 줘."],
    2: ["둘이서 경주 좀 걷고 싶어", "둘이 경주를 좀 걷고 싶어요", "둘이서 경주를 걷고 싶어", "둘이서 경주 걷고 싶어."],
    3: ["저녁 6시까지 돌아와야 해", "저녁 여섯시까지 돌아와야 돼", "저녁 6시까지는 돌아와야 해."],
    4: ["월정교랑 대능원에 가고 황리단길에서 밥도 먹자", "월정교하고 대릉원에 가고, 황리단길에서 밥도 먹자.",
        "월정교랑 대릉원 가고 황리단길에서 밥 먹자", "월정교랑 대능원 가고 황리단 길에서 밥도 먹자"],
    5: ["밥 먹고 월정교부터 가는 건 어때?", "밥 먹고 나서 월정교부터 가면 어때", "밥먹고 월정교 먼저 가면 어때요?"],
    6: ["승인하고 출발 눌러 볼게요", "승인하고 출발을 눌러볼게요.", "승인하고 출발 누를게요"],
    7: ["우산 챙겼어요 이대로 가자", "우산 챙겼어요. 이대로 가요.", "우산 챙겼어, 이대로 가요"],
    8: ["커피 한잔하고 싶은데 6시까지 갈 수 있을까", "커피 한잔 하고 싶은데, 6시까지 갈 수 있을까요?",
        "커피 한 잔 하고 싶은데 저녁 6시까지 갈 수 있을까", "커피 한잔 마시고 싶은데 여섯시까지 갈 수 있을까",
        "커피 한 잔 하고 싶은데 18시까지 도착할 수 있을까"],
    9: ["들렸을 때랑 바로 갈 때 얼마나 차이 나", "들렀을 때랑 바로 갔을 때 얼마나 차이 나요?",
        "들렸을 때랑 바로 갔을 때 얼마나 차이가 나"],
    10: ["그럼 카페에 들리자", "그럼 카페에 들러자.", "그럼 카페 들르자", "그럼 카페 들리자"],
    11: ["호수가는 다음에 가자", "호숫가는 다음에 갈게요", "호수가는 다음에 갈게."],
    12: ["응 바로 돌아가", "어, 바로 돌아가자.", "그래 바로 돌아갈게", "바로 돌아가요"],
    13: ["월정교 다음에 저녁에 가보고 싶어", "월정교! 다음에는 저녁에 가 보고 싶어요.", "월정교 다음엔 저녁에 가고 싶어",
         "월정교, 다음에 저녁에 와 보고 싶어"],
    14: ["거실 공기청정기 좀 켜 줄래?", "좋아, 거실 공기청정기 켜 줘.", "좋아 거실 공기 청정기 좀 켜줘"],
    15: ["응, 부탁해요.", "어 부탁해"],
}


@pytest.mark.parametrize("index,text", [(i, t) for i, texts in VARIANTS.items() for t in texts])
def test_each_variant_is_read_like_the_spec_sentence(index, text):
    intent = asyncio.run(understand(text, spec_ctx(SPEC_16[index])))
    assert intent.source == "rule" and intent.confidence == 1.0, (text, intent)
    assert (intent.type, intent.slots) == EXPECTED[index], text
    if index == 10:
        assert intent.clarify_question_id == spec_phrases.VISIT_REST


def test_every_spec_sentence_has_variants():
    assert sorted(VARIANTS) == list(range(16))


@pytest.mark.parametrize("text", VARIANTS[7] + VARIANTS[11] + VARIANTS[12] + VARIANTS[9] + VARIANTS[10])
def test_context_bound_variants_do_not_approve_or_answer_outside_their_context(text):
    """승인 질문(advisory 아님)과 사용자 변경안만 있을 때: 날씨 재확인 승인·카페 거절·직행 답이 되지 않는다."""
    intent = asyncio.run(understand(text, s.UnderstandContext(session_id="s", trip_id="t", pending_question=APPROVE_Q,
                                                              open_proposals=USER)))
    assert intent.type not in (s.IntentType.APPROVE, s.IntentType.ANSWER, s.IntentType.REJECT)


@pytest.mark.parametrize("text", [
    "우산 챙겼어요 이대로 가자 아니 잠깐만", "우산 챙겼어요 이대로 가자는 건 아니고", "이대로 가요", "우산 챙겼어요",
    "우산 챙겼어요 그대로 가자", "호수가는 다음에 가자 그리고 카페는 들르자", "호수가는",
])
def test_longer_or_partial_forms_are_not_the_closed_approval_or_rejection(text):
    """닫힌 문구만: 남는 말이 붙거나 조각만 있으면 날씨 재확인 승인·카페 거절 규칙이 아니다."""
    rain = asyncio.run(understand(text, spec_ctx(SPEC_16[7])))
    cafe = asyncio.run(understand(text, spec_ctx(SPEC_16[11])))
    assert not (rain.source == "rule" and rain.type == s.IntentType.APPROVE)
    assert not (cafe.source == "rule" and cafe.type == s.IntentType.REJECT)


# 날씨 재확인 승인 문구(닫힌 4문구: 명세 문장 "우산 챙겼어. 이대로 가자." 포함) × 물음 꼴(물음표, 전각 물음표, 문장 사이 쉼표·마침표)
QUESTIONED = [form.format(head, go) for head in ("우산 챙겼어", "우산 챙겼어요") for go in ("가자", "가요")
              for form in ("{0} 이대로 {1}?", "{0}. 이대로 {1}?", "{0}, 이대로 {1}？", "{0} 이대로 {1}??")]


def test_the_questioned_forms_cover_every_closed_approval_phrase():
    assert len(QUESTIONED) == 16 and {normalize(q) for q in QUESTIONED} == set(spec_phrases.THIS_WAY)


@pytest.mark.parametrize("text", QUESTIONED)
def test_approval_phrase_with_a_question_mark_is_not_an_approval(text):
    """"우산 챙겼어요 이대로 가요?"는 승인을 묻는 말이다("응?" 규칙과 같다). 날씨 재확인 질문이 걸려 있어도 승인이 아니고
    되묻는다(규칙이 잡아 LLM으로 넘기지 않는다). 파이프라인 검사(says_this_way)도 승인 문구로 보지 않는다."""
    intent = asyncio.run(understand(text, spec_ctx(SPEC_16[7])))
    assert (intent.type, intent.source, intent.clarify_question_id) == (s.IntentType.UNKNOWN, "rule", "clarify.decision")
    assert not spec_phrases.says_this_way(text)
    plain = text.replace("？", "").replace("?", "")
    assert asyncio.run(understand(plain, spec_ctx(SPEC_16[7]))).type == s.IntentType.APPROVE  # 물음표만 뺀 같은 말은 승인


@pytest.mark.parametrize("text", VARIANTS[7] + ["우산 챙겼어요 이대로 가자 아니 잠깐만", "이대로 가요"] + QUESTIONED[:4])
def test_this_way_check_reads_the_variants_like_its_rule(text):
    ruled = spec_phrases.match(variants(text), spec_ctx(SPEC_16[7]), is_question(text))
    assert spec_phrases.says_this_way(text) == (ruled is not None and ruled.type == s.IntentType.APPROVE)


@pytest.mark.parametrize("text", [
    "씽큐 메이트 불러줘", "씽큐 메이트 불러 줘.", "씽큐메이트 불러", "씽큐 메이트 불러 줄래?", "씽큐 불러줘",
    "ThinQ 메이트 불러줘", "thinq mate 불러줘", "띵큐 메이트 불러줘", "싱큐 메이트 불러 줄래", "띵큐 불러",
    "씽큐 메이트 불러줘요", "띵큐 모드로 바꿔줘", "싱큐 메이트 모드로 가자",
    "씽큐 메이트 불러 주세요", "씽큐 메이트 불러주세요.", "ThinQ 불러 주세요", "띵큐 메이트 불러 주세요!",
])
def test_calling_the_thinq_mate_switches_to_thinq_mode(text):
    intent = asyncio.run(understand(text, s.UnderstandContext(session_id="s", trip_id="t")))
    assert (intent.type, intent.slots, intent.source) == (s.IntentType.SET_MODE, {"mode": "thinq"}, "rule")


@pytest.mark.parametrize("name", mode_phrases._NAMES["thinq"])
@pytest.mark.parametrize("ending", mode_phrases._CALL_ENDINGS)
def test_every_thinq_name_with_every_calling_ending_switches_to_thinq_mode(name, ending):
    """이름 × 부르는 끝말(불러줘·불러·불러 줄래·불러 주세요·불러주세요)의 모든 조합. 끝말 표는 docs/iaynu/spec-phrase-variants.md."""
    intent = asyncio.run(understand(name + ending, s.UnderstandContext(session_id="s", trip_id="t")))
    assert (intent.type, intent.slots, intent.source) == (s.IntentType.SET_MODE, {"mode": "thinq"}, "rule")


def test_calling_endings_include_the_polite_request():
    assert {" 불러 주세요", " 불러주세요"} <= set(mode_phrases._CALL_ENDINGS)


@pytest.mark.parametrize("text", ["씽큐 메이트 불러줘 그리고 에어컨 켜", "씽큐 메이트 불러올까", "불러줘", "메이트 불러줘",
                                  "띵큐 메이트 불러서 공기청정기 켜 줘", "불러 주세요", "메이트 불러 주세요",
                                  "씽큐 메이트 불러 주세요 그리고 에어컨 켜 주세요", "케어 메이트 불러 주세요"])
def test_calling_phrases_are_closed(text):
    intent = asyncio.run(understand(text, s.UnderstandContext(session_id="s", trip_id="t")))
    assert not (intent.source == "rule" and intent.type == s.IntentType.SET_MODE)
