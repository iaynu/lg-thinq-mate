"""understand(text, ctx) -> Intent. 규칙 → (없으면) LLM 자리.

규칙은 정규화한 발화 전체가 목록의 문구와 같을 때만 맞는다. 남는 말이 있으면 규칙이 아니다.
규칙이 맞으면 confidence=1.0, source="rule". 숫자·시각은 만들지 않는다.
"""

from typing import Any, Dict, Optional

from nlu import rules
from nlu.llm import understand_llm
from nlu.normalize import variants
from schemas import Intent, IntentType, PendingQuestion, UnderstandContext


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


def understand_rules(text: str, ctx: UnderstandContext) -> Optional[Intent]:
    """규칙으로 처리하면 Intent, 규칙이 아니면 None."""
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
    return _answer(norms, ctx.pending_question, ctx.open_proposals) or _select(norms, ctx)


async def understand(text: str, ctx: UnderstandContext) -> Intent:
    return understand_rules(text, ctx) or await understand_llm(text, ctx)
