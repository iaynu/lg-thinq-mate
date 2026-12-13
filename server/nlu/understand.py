"""understand(text, ctx) -> Intent. 고정 문구 규칙 → 짧은 답 조합(nlu/replies.py) → 일상 모드로(nlu/modes.py)
→ 처음 코스로 되돌리기(nlu/reverts.py) → 비 피하기 조건(nlu/weather.py) → 짧은 추천 요청(nlu/recommends.py)
→ 시각 규칙(nlu/times.py) → LLM 해석(nlu/llm.py).

규칙은 정규화한 발화 전체가 목록의 문구와 같을 때만 맞는다. 남는 말이 있으면 규칙이 아니다.
규칙이 맞으면 confidence=1.0, source="rule". 시각은 발화에 있는 것만 "HH:MM"으로 바꿔 적는다.
"""

from typing import Any, Dict, Optional

from nlu import rules
from nlu.llm import understand_llm
from nlu.modes import asks_daily_mode
from nlu.normalize import variants
from nlu.recommends import asks_recommendation
from nlu.replies import is_question, reply_kind
from nlu.reverts import reverts_to_first
from nlu.times import spoken_times, understand_time
from nlu.weather import rain_condition
from schemas import Intent, IntentType, PendingQuestion, UnderstandContext


def _rule(type_: IntentType, slots: Optional[Dict[str, Any]] = None, **extra: Any) -> Intent:
    return Intent(type=type_, slots=slots or {}, confidence=1.0, source="rule", **extra)


def _clarify(question_id: str) -> Intent:
    """규칙은 맞지만 지금 맥락에서는 뜻을 정할 수 없다. 되묻는다."""
    return _rule(IntentType.UNKNOWN, needs_clarification=True, clarify_question_id=question_id)


def _fixed_reply(text: str, norms) -> Optional[str]:
    """고정 문구의 긍정·부정·보류. "그걸로 해?"처럼 물음표가 있는 긍정 문구는 답이 아니라 질문이다."""
    for kind, phrases in (("yes", rules.YES), ("no", rules.NO), ("hold", rules.HOLD)):
        if any(n in phrases for n in norms):
            return None if kind == "yes" and is_question(text) else kind
    return None


def _answer(kind: Optional[str], pending: Optional[PendingQuestion], open_proposals=()) -> Optional[Intent]:
    """긍정·부정·보류(yes·no·hold). 직전 질문 종류로 뜻을 정한다. 짧은 답이 아니면(None) None."""
    if kind is None:
        return None
    if pending is None:
        if open_proposals:
            # 질문은 없지만 열린 변경안이 있다: 대상 없는 결정으로 낸다. 승인으로 볼지는 M6가 정한다.
            type_ = {"yes": IntentType.APPROVE, "no": IntentType.REJECT, "hold": IntentType.HOLD}[kind]
            return _rule(type_, {})
        return _clarify("clarify.no_question")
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
    return _answer(_fixed_reply(text, norms), ctx.pending_question, ctx.open_proposals) or _select(norms, ctx)


def _combined_reply(text: str, ctx: UnderstandContext) -> Optional[str]:
    """짧은 답 조합. 변경 동사("바꿔 줘") 등은 승인 질문이 걸려 있을 때만 답으로 본다."""
    pending = ctx.pending_question
    asked = pending is not None and pending.kind == "approve_proposal"
    reverting = asked and any(p.trigger == "revert" and pending.proposal_id in (None, p.id)
                              for p in ctx.open_proposals)
    return reply_kind(text, asked, reverting)


async def understand(text: str, ctx: UnderstandContext) -> Intent:
    intent = understand_rules(text, ctx) or _answer(_combined_reply(text, ctx), ctx.pending_question,
                                                    ctx.open_proposals)
    if intent is not None:
        return intent
    if asks_daily_mode(text):
        return _rule(IntentType.SET_MODE, {"mode": "daily"})
    if reverts_to_first(text):
        return _rule(IntentType.REVERT, {"which": "first"})
    rain = rain_condition(text)
    if rain is not None:
        return _rule(IntentType.SET_CONDITION, {"conditions": [rain]})
    if ctx.pending_question is None and asks_recommendation(text):  # 질문이 걸려 있으면 지금 경로 그대로
        return _rule(IntentType.RECOMMEND)
    times = spoken_times(text, ctx.trip_id)
    return understand_time(text, ctx, times) or await understand_llm(text, ctx, times)
