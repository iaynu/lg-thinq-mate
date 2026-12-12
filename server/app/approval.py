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
) -> Target:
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
        return ("approve", named) if named in open_ids else ("clarify", "target_not_open")
    if len(open_ids) != 1:
        return ("clarify", "ambiguous_target")  # AMBIGUOUS_TARGET: "어느 쪽이요?"
    if observed.proposal_id != open_ids[0]:
        return ("clarify", "observed_mismatch")  # 사용자가 본 변경안과 열린 변경안이 다르다
    return ("approve", open_ids[0])
