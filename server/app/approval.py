"""음성 승인 대상 정하기(승인 규칙). 턴 처리 쪽에서 게이트로 넘기기 전에 부르는 순수 함수다.

게이트(app/core.py의 decide)는 입력 방식과 무관하게 같은 검사만 한다.
"열린 변경안 1개" 규칙은 대상 없는 "응"을 어디에 묶을지의 문제라 여기서 정한다.
"""

from typing import Optional, Sequence, Tuple

from schemas import ChangeProposal, Intent, IntentType, Observed, PendingQuestion

Target = Tuple[str, str]
"""("approve", proposal_id) | ("clarify", 이유) | ("ignore", 이유)"""

TARGET_SLOT = "proposal_id"  # TBD(M2): 발화가 대상을 지정할 때 슬롯 이름
# 질문 없이 열리는 상황 변경안의 까닭(ProposalTrigger 중 user·revert를 뺀 것). 이 변경안만 질문 없는 "아니"로 닫는다.
SITUATION_TRIGGERS = ("rain", "delay", "hours", "rest", "nearby")
# 질문 없는 "아니"를 거절로 받는 확신도 하한. 규칙으로 읽은 말(1.0)만 넘는다(LLM 의도는 최대 0.8).
SEEN_NO_MIN_CONFIDENCE = 0.9


def resolve_approval_target(
    intent: Intent,
    observed: Observed,
    open_proposals: Sequence[ChangeProposal],
    pending_question: Optional[PendingQuestion],
    barge_in: bool,
    min_confidence: float,
    check_observed: bool = True,
) -> Target:
    """대상을 먼저 정하고(지정이 있으면 그것, 없으면 열린 1개), 승인은 observed.proposal_id가 그 대상과
    같을 때만 넘긴다. 예외 없음: 다르거나 비어 있으면 observed_mismatch로 재확인한다.
    check_observed=False는 거절·보류 전용(resolve_decision_target)."""
    if intent.type != IntentType.APPROVE:
        return ("ignore", "not_approve")
    if pending_question is None or pending_question.kind != "approve_proposal":
        return ("ignore", "no_approval_question")  # 직전 질문이 승인 요청이 아니면 "응"은 승인이 아니다
    if intent.confidence < min_confidence:
        return ("clarify", "low_confidence")
    if barge_in:
        return ("clarify", "barge_in")  # TTS 재생 중의 승인 발화는 멈춘 뒤 다시 확인한다

    open_ids = [p.id for p in open_proposals if p.status == "open"]
    named = intent.slots.get(TARGET_SLOT)
    if named is not None:
        if named not in open_ids:
            return ("clarify", "target_not_open")
        target = named
    elif len(open_ids) != 1:
        return ("clarify", "ambiguous_target")  # AMBIGUOUS_TARGET: "어느 쪽이요?"
    else:
        target = open_ids[0]
    if check_observed and observed.proposal_id != target:
        return ("clarify", "observed_mismatch")  # 사용자가 보거나 들은 변경안이 대상과 다르다(비어 있어도)
    return ("approve", target)


DECISION_INTENTS = (IntentType.APPROVE, IntentType.REJECT, IntentType.HOLD)


def seen_situation_no(intent: Intent, observed: Observed, open_proposals: Sequence[ChangeProposal]) -> Optional[str]:
    """질문 없이 화면에 보이는 상황 변경안에 대한 "아니"면 그 변경안 ID, 아니면 None(개발 C 병합, Fable 검토).

    모두 맞아야 한다: 거절 의도, 확신도 SEEN_NO_MIN_CONFIDENCE 이상(규칙으로 읽은 말. LLM 거절은 닫지 못한다),
    열린 변경안이 정확히 1개이고 사용자가 그것을 보고 있음(observed.proposal_id), 그 변경안이 상황으로 열린 것
    (SITUATION_TRIGGERS: 질문 없이 열린다), 발화가 다른 변경안을 지정하지 않음. 사용자가 만든 초안(user)과
    되돌리기(revert)는 늘 승인 질문을 거치므로 예전 규칙 그대로다(질문 없는 "아니"는 되묻기).
    걸린 질문이 있는지는 부르는 쪽이 본다(resolve_decision_target: 질문 없음, pipeline.route: 닫힌 질문 뒤)."""
    if intent.type != IntentType.REJECT or intent.confidence < SEEN_NO_MIN_CONFIDENCE:
        return None
    opened = [p for p in open_proposals if p.status == "open"]
    if len(opened) != 1 or opened[0].id != observed.proposal_id or opened[0].trigger not in SITUATION_TRIGGERS:
        return None
    if intent.slots.get(TARGET_SLOT) not in (None, observed.proposal_id):
        return None
    return observed.proposal_id


def seen_situation(observed: Observed, open_proposals: Sequence[ChangeProposal]) -> bool:
    """열린 변경안이 정확히 1개이고, 상황으로 열린 안(질문 없이 열린다)이며, 사용자가 그것을 보고 있는가.
    pipeline.route가 닫힌 질문 뒤의 "응"을 열린 안 1개의 재확인으로 보낼 때 쓴다(거절 쪽은 seen_situation_no)."""
    return (len(open_proposals) == 1 and open_proposals[0].id == observed.proposal_id
            and open_proposals[0].trigger in SITUATION_TRIGGERS)


def resolve_decision_target(
    intent: Intent,
    observed: Observed,
    open_proposals: Sequence[ChangeProposal],
    pending_question: Optional[PendingQuestion],
    barge_in: bool,
    min_confidence: float,
) -> Target:
    """승인·거절·보류의 대상 정하기. 승인은 resolve_approval_target 그대로다.
    거절·보류도 같은 대상 규칙(직전 질문·지정 또는 열린 변경안 1개)을 따르되, observed 확인과
    끼어들기 재확인은 승인에만 한다(되돌릴 수 있는 결정이라 재확인 없이 성립한다).
    거절 하나만 앞선 질문이 없어도 받는다: 보고 있는 상황 변경안에 대한 규칙 "아니"일 때다(seen_situation_no).
    다른 질문이 걸려 있으면 "아니"는 그 질문의 답이다."""
    if intent.type not in DECISION_INTENTS:
        return ("ignore", "not_decision")
    if intent.type == IntentType.APPROVE:
        return resolve_approval_target(intent, observed, open_proposals, pending_question, barge_in, min_confidence)
    if pending_question is None and intent.confidence >= min_confidence:
        seen = seen_situation_no(intent, observed, open_proposals)
        if seen is not None:
            return ("approve", seen)
    as_approve = intent.model_copy(update={"type": IntentType.APPROVE})
    return resolve_approval_target(as_approve, observed, open_proposals, pending_question, False, min_confidence,
                                   check_observed=False)
