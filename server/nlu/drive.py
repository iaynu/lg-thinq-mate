"""⑧ 주행의 말 규칙(닫힌 목록, 문구 전체가 같을 때만 맞는다).

- depart: "다음 목적지로 가자"(문맥 없이 늘 맞는다).
- approve: "들렀다 가자". 지금 열린 변경안이 정확히 1개이고 그것이 근처 제안(nearby)일 때만 승인을 낸다.
  아니면(사용자 초안 화면, 변경안 없음·여럿) 규칙을 내지 않고 다음 단계(LLM)로 넘긴다. 승인은 지금 게이트를 그대로 지난다
  (질문이 없으면 확인 질문 한 번).
- reject: "다음에 갈게". 같은 조건에서만 거절을 낸다.
"""

from typing import Dict, List, Optional

from nlu.normalize import normalize
from schemas import Intent, IntentType, UnderstandContext

DEPART = {normalize(p) for p in (
    "다음 목적지로 가자", "다음 목적지로 가줘", "다음 목적지로 출발해", "다음 목적지로 출발하자",
    "출발해", "출발해줘", "이제 출발해",  # "출발하자"는 골든 라벨이 문맥마다 달라 LLM 몫
)}
VISIT = {normalize(p) for p in ("들렀다 가자", "들렀다 갈게", "들렀다 가요")}
LATER = {normalize(p) for p in ("다음에 갈게", "다음에 갈게요", "다음에 가자")}


def _nearby_id(ctx: UnderstandContext) -> Optional[str]:
    """열린 변경안이 정확히 1개이고 근처 제안(nearby)이면 그 ID."""
    if len(ctx.open_proposals) == 1 and ctx.open_proposals[0].trigger == "nearby":
        return ctx.open_proposals[0].id
    return None


def match(norms: List[str], ctx: UnderstandContext) -> Optional[Intent]:
    """정규화한 발화 형태들(variants)이 이 파일의 닫힌 목록과 같으면 Intent, 아니면 None."""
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
