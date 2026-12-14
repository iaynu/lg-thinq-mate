"""understand(text, ctx) -> Intent. 규칙 → (없으면) LLM 자리.

규칙은 정규화한 발화 전체가 목록의 문구와 같을 때만 맞는다. 남는 말이 있으면 규칙이 아니다.
규칙이 맞으면 confidence=1.0, source="rule". 숫자는 만들지 않는다. 시각은 시각 질문이 걸려 있을 때 발화 전체가 시각이면 말한 그대로(H:MM + meridiem) 읽는다.
"""

from typing import Any, Dict, Optional

from nlu import rules
from nlu.llm import understand_llm
from nlu.normalize import variants
from nlu.timeparse import parse_time
from schemas import Intent, IntentType, PendingQuestion, UnderstandContext


MAX_RULE_TEXT_LEN = 100  # 닫힌 문구의 가장 긴 것보다 훨씬 길다


def _rule(type_: IntentType, slots: Optional[Dict[str, Any]] = None, **extra: Any) -> Intent:
    return Intent(type=type_, slots=slots or {}, confidence=1.0, source="rule", **extra)


def _clarify(question_id: str) -> Intent:
    """규칙은 맞지만 지금 맥락에서는 뜻을 정할 수 없다. 되묻는다."""
    return _rule(IntentType.UNKNOWN, needs_clarification=True, clarify_question_id=question_id)


def _answer(norms, pending: Optional[PendingQuestion], open_proposals=()) -> Optional[Intent]:
    """긍정·부정·보류. 직전 질문 종류로 뜻을 정한다. 이 계층의 문구가 아니면 None."""
    for kind, phrases in (("yes", rules.YES), ("no", rules.NO), ("hold", rules.HOLD)):
        if any(n in phrases for n in norms):
            break
    else:
        return None
    if pending is None:
        if open_proposals:
            # 질문은 없지만 열린 변경안이 있다: 대상 없는 결정으로 낸다. 승인으로 볼지는 M6가 정한다.
            type_ = {"yes": IntentType.APPROVE, "no": IntentType.REJECT, "hold": IntentType.HOLD}[kind]
            return _rule(type_, {})
        return _clarify("clarify.no_question")
    if pending.kind == "mode_switch":
        if kind == "yes":
            return _rule(IntentType.ANSWER, {"value": "keep"})
        return _clarify("clarify.unsupported_answer")  # "아니"는 understand_rules가 먼저 end로 본다
    if pending.kind == "approve_proposal":
        slots = {"proposal_id": pending.proposal_id} if pending.proposal_id else {}
        type_ = {"yes": IntentType.APPROVE, "no": IntentType.REJECT, "hold": IntentType.HOLD}[kind]
        return _rule(type_, slots)
    if pending.kind == "more_candidates" and kind == "yes":
        return _rule(IntentType.MORE_DETAILS, {"what": "rest"})
    return _clarify("clarify.unsupported_answer")  # 그 질문에 대한 이 답은 규칙표에 없다


def _select(norms, ctx: UnderstandContext) -> Optional[Intent]:
    for n in norms:
        rank = rules.match_rank(n)
        if rank is None:
            continue
        if not ctx.candidate_ids:
            return _clarify("clarify.no_candidates")
        if rank > len(ctx.candidate_ids):
            return _clarify("clarify.rank_out_of_range")
        return _rule(IntentType.SELECT_CANDIDATE, {"ranks": [rank]})
    return None


def _meridiem_answer(norms, pending: PendingQuestion) -> Optional[Intent]:
    """보기 있는 시각 질문의 "오전"·"오후" 한마디 답: 걸린 질문의 choices에 있는 값만 고른다(없거나 모호하면 None)."""
    hours = {}
    for choice in pending.choices:
        head, _, tail = choice.value.partition(":")
        if not (head.isdigit() and tail.isdigit() and len(tail) == 2 and 0 <= int(head) <= 23):
            return None  # 24시간 HH:MM 보기가 아니다
        hours[choice.value] = int(head)
    if len(hours) < 2:
        return None
    pick = None
    if sorted(hours.values()) == [0, 12]:  # [정오, 자정]
        noon = [v for v, h in hours.items() if h == 12]
        midnight = [v for v, h in hours.items() if h == 0]
        if any(n in rules.ANSWER_NOON for n in norms):
            pick = noon
        elif any(n in rules.ANSWER_MIDNIGHT for n in norms):
            pick = midnight
    elif any(n in rules.ANSWER_AM for n in norms):
        pick = [v for v, h in hours.items() if h < 12]
    elif any(n in rules.ANSWER_PM for n in norms):
        pick = [v for v, h in hours.items() if h >= 12]
    if pick is not None and len(pick) == 1:
        return _rule(IntentType.ANSWER, {"value": pick[0]})
    return None


def _typed_answer(norms, text: str, pending: Optional[PendingQuestion]) -> Optional[Intent]:
    """질문 종류에 묶는 닫힌 답: 시각 질문(condition_value), 장소 확인(place_confirm), 평가(rating)."""
    if pending is None:
        return None
    if pending.kind == "condition_value" and pending.condition_key in ("arrive_by", "return_by"):
        picked = _meridiem_answer(norms, pending)  # 보기 있는 질문의 "오후"·"정오" 한마디(시각 규칙보다 먼저)
        if picked is not None:
            return picked
        found = parse_time(text)
        if found is None:
            if any(n in rules.TIME_FREE for n in norms):
                return _rule(IntentType.SET_CONDITION, {"conditions": [
                    {"key": pending.condition_key, "unlimited": True}]})
            return None
        return _rule(IntentType.SET_CONDITION, {"conditions": [
            {"key": pending.condition_key, "value": found.value, "meridiem": found.meridiem}]})
    if pending.kind == "place_confirm":
        if any(n in rules.PLACE_YES for n in norms):
            return _rule(IntentType.ANSWER, {"value": "yes"})
        if any(n in rules.PLACE_NO for n in norms):
            return _rule(IntentType.ANSWER, {"value": "no"})
    if pending.kind == "rating":
        for n in norms:
            if n in rules.RATING_SCORE:
                return _rule(IntentType.ANSWER, {"value": rules.RATING_SCORE[n]})
            if n in rules.RATING_SKIP:
                return _rule(IntentType.ANSWER, {"value": "skip"})
    return None


def understand_rules(text: str, ctx: UnderstandContext) -> Optional[Intent]:
    """규칙으로 처리하면 Intent, 규칙이 아니면 None."""
    if len(text) > MAX_RULE_TEXT_LEN:  # 비정상적으로 긴 발화는 규칙 계층을 모두 건너뛴다
        return None
    norms = variants(text)
    if not norms[0]:
        return None
    for n in norms:
        if n in rules.CONTROLS:
            type_, slots = rules.CONTROLS[n]
            return _rule(type_, dict(slots))
    pending = ctx.pending_question
    if pending is not None and pending.kind == "mode_switch":
        for n in norms:
            if n in rules.MODE_SWITCH_KEEP:
                return _rule(IntentType.ANSWER, {"value": "keep"})
            if n in rules.MODE_SWITCH_END:
                return _rule(IntentType.ANSWER, {"value": "end"})
    return (_typed_answer(norms, text, pending) or _answer(norms, pending, ctx.open_proposals)
            or _select(norms, ctx))


async def understand(text: str, ctx: UnderstandContext) -> Intent:
    return understand_rules(text, ctx) or await understand_llm(text, ctx)
