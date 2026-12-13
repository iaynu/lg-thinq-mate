"""음성 승인 대상 정하기(승인 규칙). 턴 처리 쪽에서 게이트로 넘기기 전에 부르는 순수 함수다.

게이트(app/core.py의 decide)는 입력 방식과 무관하게 같은 검사만 한다.
"열린 변경안 1개" 규칙은 대상 없는 "응"을 어디에 묶을지의 문제라 여기서 정한다.
"""

from typing import Optional, Sequence, Tuple

from schemas import ChangeProposal, Intent, IntentType, Observed, PendingQuestion

Target = Tuple[str, str]
"""("approve", proposal_id) | ("clarify", 이유) | ("ignore", 이유)"""

TARGET_SLOT = "proposal_id"  # TBD(M2): 발화가 대상을 지정할 때 슬롯 이름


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
    거절 하나만 앞선 질문이 없어도 받는다: 열린 변경안이 정확히 1개이고 사용자가 그것을 보고 있을 때다
    (상황 주입의 변경안은 질문 없이 열린다). 다른 질문이 걸려 있으면 "아니"는 그 질문의 답이다."""
    if intent.type not in DECISION_INTENTS:
        return ("ignore", "not_decision")
    if intent.type == IntentType.APPROVE:
        return resolve_approval_target(intent, observed, open_proposals, pending_question, barge_in, min_confidence)
    if intent.type == IntentType.REJECT and pending_question is None and intent.confidence >= min_confidence:
        open_ids = [p.id for p in open_proposals if p.status == "open"]
        if open_ids == [observed.proposal_id] and intent.slots.get(TARGET_SLOT) in (None, observed.proposal_id):
            return ("approve", observed.proposal_id)
    as_approve = intent.model_copy(update={"type": IntentType.APPROVE})
    return resolve_approval_target(as_approve, observed, open_proposals, pending_question, False, min_confidence,
                                   check_observed=False)
