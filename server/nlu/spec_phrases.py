"""명세 시연 사용자 발화(LG_AI_Mate_음성_스크립트.md 2장, 16문장)의 닫힌 규칙.

문구 전체가 같을 때만 맞는다(정규화: 공백·문장부호 제거, 끝의 "요" 떼기). 남는 말이 있으면 규칙이 아니다.
16문장 가운데 "저녁 여섯 시까지 돌아와야 해"(시각 규칙), "승인하고 출발을 눌러 볼게요"(nlu/rules.py APPROVE_COURSE),
"응, 부탁해"(긍정 답)는 다른 규칙이 읽는다. 문맥이 맞지 않으면 None을 내고 다음 층으로 넘긴다(승인·거절·답은 그 질문·
변경안이 있을 때만). 숫자는 만들지 않는다. LLM 모양·지시문은 바꾸지 않는다(규칙 전용 값만 쓴다).

| 문장 | 의도 |
|---|---|
| 오늘은 둘이서 가볍게 다녀올까 | start_travel |
| 아 저기 좋아 여행 후보에 넣어 줘 | start_travel(영상에서 후보 넣기는 화면 몫. 말은 여행 모드로) |
| 둘이서 경주를 좀 걷고 싶어 | set_condition companions=friends(연인은 friends), mood=culture |
| 월정교랑 대릉원에 가고 황리단길에서 밥도 먹자 | select_candidate names(목록이 없으면 되묻기) |
| 밥 먹고 월정교부터 가면 어때 | edit_plan move 월정교 → 2번째 |
| 우산 챙겼어 이대로 가자 | 날씨 재확인 질문(advisory:)의 승인. 그 밖에는 되묻기(clarify.decision). 물음표가 붙으면("…이대로 가요?") 어디서든 되묻기 |
| 커피 한 잔 하고 싶은데 여섯 시까지 갈 수 있을까 | request_rest place=카페 |
| 들렀을 때랑 바로 갈 때 얼마나 차이 나 | more_details detail(열린 카페 변경안이 있을 때) |
| 그럼 카페에 들르자 | 승인 재확인(clarify.visit_rest, 열린 카페 변경안이 있을 때) |
| 호숫가는 다음에 가자 | 열린 카페 변경안 1개의 거절 |
| 응 바로 돌아가자 | 직행 확인(direct:)의 답 direct |
| <장소> 다음엔 저녁에 가 보고 싶어 | 회고 질문(rating:)의 답 again:<장소> |
| 좋아 거실 공기청정기 좀 켜 줄래 | set_mode thinq(가전 제어는 시연 화면 몫) |
"""

from typing import Any, Dict, List, Optional

from nlu.normalize import normalize, variants
from nlu.replies import is_question
from schemas import Intent, IntentType, PendingQuestion, UnderstandContext

ADVISORY_PREFIX, DIRECT_PREFIX, RATING_PREFIX = "advisory:", "direct:", "rating:"
VISIT_REST = "clarify.visit_rest"
REVISIT_TAILS = ("다음엔 저녁에 가 보고 싶어", "다음엔 저녁에 가보고 싶어", "또 가고 싶어", "다음에 또 가고 싶어",
                 # 음성 인식 표기 변형(발표 전 안정화, docs/iaynu/spec-phrase-variants.md)
                 "다음에 저녁에 가 보고 싶어", "다음에는 저녁에 가 보고 싶어", "다음엔 저녁에 가고 싶어",
                 "다음에 저녁에 가고 싶어", "다음엔 저녁에 와 보고 싶어", "다음에 저녁에 와 보고 싶어")
# "어디가 제일 좋았어요?"에 장소로 답한 말: 이름만, 또는 이름 + "(이/가) (제일) 좋았어" → good:<장소>
GOOD_TAILS = ("", "좋았어", "이 좋았어", "가 좋았어", "제일 좋았어", "이 제일 좋았어", "가 제일 좋았어")


def _set(*phrases: str) -> frozenset:
    return frozenset(normalize(p) for p in phrases)


def _each(*parts) -> frozenset:
    """닫힌 조각들의 곱(모든 조합). 조각마다 정해진 말만 넣는다: 부분 일치·느슨한 규칙이 아니다."""
    out = [""]
    for choices in parts:
        out = [head + choice for head in out for choice in choices]
    return _set(*out)


# 맨 앞 문장이 명세 문장이고, 나머지는 음성 인식이 흔히 내는 표기 변형이다(발표 전 안정화 2026-12-17,
# 표: docs/iaynu/spec-phrase-variants.md). 띄어쓰기·문장부호·끝의 "요"는 normalize·variants가 이미 흡수한다.
START = _set("오늘은 둘이서 가볍게 다녀올까", "오늘 둘이서 가볍게 다녀올까", "오늘은 둘이 가볍게 다녀올까",
             "아 저기 좋아 여행 후보에 넣어 줘", "저기 좋아 여행 후보에 넣어 줘", "아 저기 좋다 여행 후보에 넣어 줘",
             "아 저기 좋아 여행 후보로 넣어 줘", "여행 후보에 넣어 줘")
WALK = _set("둘이서 경주를 좀 걷고 싶어", "둘이서 경주 좀 걷고 싶어", "둘이 경주를 좀 걷고 싶어", "둘이서 경주를 걷고 싶어",
            "둘이서 경주 걷고 싶어")
PICK = _each(("월정교랑 ", "월정교하고 "), ("대릉원", "대능원"), ("에 가고 ", " 가고 "),
             ("황리단길에서 밥도 먹자", "황리단길에서 밥 먹자"))
MOVE = _set("밥 먹고 월정교부터 가면 어때", "밥 먹고 월정교부터 가는 건 어때", "밥 먹고 나서 월정교부터 가면 어때",
            "밥 먹고 월정교 먼저 가면 어때")
THIS_WAY = _each(("우산 챙겼어 ", "우산 챙겼어요 "), ("이대로 가자", "이대로 가요"))  # 승인: 닫힌 4문구
REST = _each(("커피 한 잔 ",), ("하고 싶은데 ", "마시고 싶은데 "),
             ("여섯 시", "6시", "18시", "저녁 여섯 시", "저녁 6시"), ("까지 갈 수 있을까", "까지 도착할 수 있을까"))
COMPARE = _each(("들렀을 때랑 ", "들렸을 때랑 "), ("바로 갈 때 ", "바로 갔을 때 "), ("얼마나 차이 나", "얼마나 차이가 나"))
VISIT = _set("그럼 카페에 들르자", "그럼 카페에 들리자", "그럼 카페에 들러자", "그럼 카페 들르자", "그럼 카페 들리자")
LATER = _each(("호숫가는 ", "호수가는 "), ("다음에 가자", "다음에 갈게"))  # 거절: 닫힌 4문구
DIRECT = _each(("", "응 ", "어 ", "그래 "), ("바로 돌아가자", "바로 돌아가", "바로 돌아갈게"))
THINQ = _each(("좋아 ", ""), ("거실 공기청정기 ",), ("좀 ", ""), ("켜 줄래", "켜 줘"))
_TAILS = {"again:": tuple(normalize(t) for t in REVISIT_TAILS), "good:": tuple(normalize(t) for t in GOOD_TAILS)}


def _rule(type_: IntentType, slots: Optional[Dict[str, Any]] = None, **extra: Any) -> Intent:
    return Intent(type=type_, slots=slots or {}, confidence=1.0, source="rule", **extra)


def _clarify(question_id: str) -> Intent:
    return _rule(IntentType.UNKNOWN, needs_clarification=True, clarify_question_id=question_id)


def _asked(pending: Optional[PendingQuestion], prefix: str) -> bool:
    return pending is not None and pending.question_id.startswith(prefix)


def _rest_ids(ctx: UnderstandContext) -> List[str]:
    return [p.id for p in ctx.open_proposals if p.trigger == "rest"]


def says_this_way(text: str) -> bool:
    """"우산 챙겼어. 이대로 가자." 모양인가(문맥은 보지 않는다). 파이프라인이 첫 초안의 날씨 재확인에만 승인으로 둔다.
    규칙(match)과 같은 비교 형태(normalize.variants: 끝의 "요" 뗀 것 포함)로 본다. 물음표가 붙은 말("…이대로 가요?")은
    승인을 묻는 말이지 승인이 아니다("응?"과 같다, nlu/replies.py is_question). normalize가 물음표를 지우므로 원문에서 본다."""
    return not is_question(text) and any(n in THIS_WAY for n in variants(text))


def _revisit(norms: List[str], pending: Optional[PendingQuestion]) -> Optional[Intent]:
    """회고 질문의 보기 이름 + 말 → 그 보기. 다시 가고 싶다는 말은 again:<장소>, 이름만·"좋았어"는 good:<장소>.
    이름은 보기 라벨("<이름> 또 가고 싶어요", "<이름> 좋았어요")에서 읽는다. 보기에 없는 이름·말은 None."""
    if not _asked(pending, RATING_PREFIX) or pending.kind != "rating":
        return None
    for choice in pending.choices:
        kind = next((k for k in _TAILS if choice.value.startswith(k)), None)
        if kind is None:
            continue
        name = normalize(choice.label.rsplit(" 또 ", 1)[0] if kind == "again:" else choice.label.rsplit(" ", 1)[0])
        if any(n == name + tail for n in norms for tail in _TAILS[kind]):
            return _rule(IntentType.ANSWER, {"value": choice.value})
    return None


def match(norms: List[str], ctx: UnderstandContext, asking: bool) -> Optional[Intent]:
    """정규화한 발화 형태들이 이 파일의 문장과 같고 문맥이 맞으면 Intent, 아니면 None.
    asking: 원문에 물음표가 있는가(nlu/replies.py is_question. normalize가 물음표를 지우므로 부르는 쪽이 원문에서 본다).
    물음표가 붙은 승인 문구는 승인이 아니라 되묻기다(다음 층·LLM으로 넘기지 않는다: 승인으로 읽힐 수 있다)."""
    def said(phrases: frozenset) -> bool:
        return any(n in phrases for n in norms)

    pending = ctx.pending_question
    if said(START):
        return _rule(IntentType.START_TRAVEL)
    if said(WALK):
        return _rule(IntentType.SET_CONDITION, {"conditions": [{"key": "companions", "value": "friends"},
                                                                {"key": "mood", "value": "culture"}]})
    if said(PICK):
        if not ctx.candidate_ids:
            return _clarify("clarify.no_candidates")
        return _rule(IntentType.SELECT_CANDIDATE, {"names": ["월정교", "대릉원", "황리단길"]})
    if said(MOVE):
        return _rule(IntentType.EDIT_PLAN, {"op": "move", "place": "월정교", "to_rank": 2})
    if said(THIS_WAY):
        if not asking and _asked(pending, ADVISORY_PREFIX) and pending.proposal_id:
            return _rule(IntentType.APPROVE, {"proposal_id": pending.proposal_id})
        return _clarify("clarify.decision")
    if said(REST):
        return _rule(IntentType.REQUEST_REST, {"place": "카페"})
    if said(THINQ):
        return _rule(IntentType.SET_MODE, {"mode": "thinq"})
    rest = _rest_ids(ctx)
    if said(COMPARE) and rest:
        return _rule(IntentType.MORE_DETAILS, {"what": "detail"})
    if said(VISIT) and rest:
        return _clarify(VISIT_REST)
    if said(LATER) and len(rest) == 1:
        return _rule(IntentType.REJECT, {"proposal_id": rest[0]})
    if said(DIRECT) and _asked(pending, DIRECT_PREFIX):
        return _rule(IntentType.ANSWER, {"value": "direct"})
    return _revisit(norms, pending)
