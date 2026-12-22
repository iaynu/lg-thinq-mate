"""⑧ 주행의 말 규칙(닫힌 목록, 문구 전체가 같을 때만 맞는다).

- depart: "다음 목적지로 가자"(문맥 없이 늘 맞는다).
- approve: "들렀다 가자". 지금 열린 변경안이 정확히 1개이고 그것이 근처 제안(nearby)이나 들렀다 가는 안(rest,
  명세 시연 카페)일 때만 승인을 낸다.
  아니면(사용자 초안 화면, 변경안 없음·여럿) 규칙을 내지 않고 다음 단계(LLM)로 넘긴다. 승인은 지금 게이트를 그대로 지난다
  (질문이 없으면 확인 질문 한 번).
- reject: "다음에 갈게". 같은 조건에서만 거절을 낸다.
- 승인 질문(approve_proposal)이 걸려 있을 때 가리키는 것 없는 출발 말("출발하자"·"지금 가자"·"출발해")은 승인인지
  출발인지 모른다: 규칙이 되묻는다(clarify.decision, 질문은 그대로). "그걸로 가자"처럼 변경안을 가리키면 이 목록이 아니다.
  "다음 목적지로 …"는 늘 출발이다.
"""

from typing import Dict, List, Optional

from nlu.normalize import normalize
from schemas import Intent, IntentType, UnderstandContext

DEPART = {normalize(p) for p in (
    "다음 목적지로 가자", "다음 목적지로 가줘", "다음 목적지로 출발해", "다음 목적지로 출발하자",
    "출발해", "출발해줘", "이제 출발해",  # "출발하자"는 골든 라벨이 문맥마다 달라 LLM 몫
    # 화면 버튼 [다음 장소로 출발]과 같은 말(음성 점검 2차 2026-12-22). 가리키는 곳이 분명해 "다음 목적지로"와 같게 늘 출발이다
    "다음 장소로 출발", "다음 장소로 출발해", "다음 장소로 출발해줘", "다음 장소로 출발하자", "다음 장소로 가자", "다음 장소로 가줘",
)}
# 승인 질문이 걸렸을 때 되묻는 출발 말(평가 U-265·U-304·U-323: LLM이 승인으로 읽은 적이 있다)
GO_WHILE_ASKED = {normalize(p) for p in (
    "출발하자", "출발해", "출발해줘", "출발할게", "지금 출발하자", "이제 출발하자", "바로 출발하자", "이제 출발해",
    "바로 출발할게", "가자", "지금 가자", "이제 가자", "바로 가자", "지금 가", "이제 가",
    # 물음표 없는 "이대로 출발하자"는 nlu/rules.py APPROVE_AS_IS가 먼저 읽는다. 여기 남긴 것은 "이대로 출발하자?" 같은 물음용
    "이대로 출발하자", "이대로 출발해줘", "이대로 출발해",
)}
NEXT_STOP = {p for p in DEPART if p.startswith((normalize("다음 목적지"), normalize("다음 장소")))}
VISIT = {normalize(p) for p in ("들렀다 가자", "들렀다 갈게", "들렀다 가요")}
LATER = {normalize(p) for p in ("다음에 갈게", "다음에 갈게요", "다음에 가자")}


def _nearby_id(ctx: UnderstandContext) -> Optional[str]:
    """열린 변경안이 정확히 1개이고 근처 제안(nearby)이나 들렀다 가는 안(rest)이면 그 ID."""
    if len(ctx.open_proposals) == 1 and ctx.open_proposals[0].trigger in ("nearby", "rest"):
        return ctx.open_proposals[0].id
    return None


def match(norms: List[str], ctx: UnderstandContext) -> Optional[Intent]:
    """정규화한 발화 형태들(variants)이 이 파일의 닫힌 목록과 같으면 Intent, 아니면 None."""
    asked = ctx.pending_question is not None and ctx.pending_question.kind == "approve_proposal"
    if asked and not any(n in NEXT_STOP for n in norms) and any(n in GO_WHILE_ASKED for n in norms):
        return Intent(type=IntentType.UNKNOWN, slots={}, confidence=1.0, source="rule", needs_clarification=True,
                      clarify_question_id="clarify.decision")
    if any(n in DEPART for n in norms):
        return Intent(type=IntentType.DEPART, slots={}, confidence=1.0, source="rule")
    for phrases, type_ in ((VISIT, IntentType.APPROVE), (LATER, IntentType.REJECT)):
        if any(n in phrases for n in norms):
            target = _nearby_id(ctx)
            if target is None:
                return None
            slots: Dict[str, str] = {"proposal_id": target}
            return Intent(type=type_, slots=slots, confidence=1.0, source="rule")
    return None
