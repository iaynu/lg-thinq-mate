"""흔한 문장의 닫힌 규칙(rules-more). 골든셋 tune에서 규칙이 못 잡아 LLM으로 가던 말 가운데, 뜻이 하나로 닫히는 것만 더한다.

승인·종료 의도는 더하지 않는다(확인 질문을 거치는 지금 구조 유지). 모두 발화 전체가 같을 때만 맞는다.
rules.CONTROLS가 setdefault로 흡수하므로 기존 항목이 먼저다. 값은 LLM이 같은 말에서 내는 슬롯과 같은 모양이다.
"""

from typing import Dict, Tuple

from nlu.normalize import normalize
from schemas import IntentType

HOLD_EXTRA = ("잠깐 보류해", "나중에 볼게", "나중에 볼게요", "잠깐 보류해줘", "잠시 보류해")


def _condition(key: str, **fields) -> dict:
    return {"conditions": [dict(key=key, **fields)]}


_SET = IntentType.SET_CONDITION
_RAW: Dict[str, Tuple[IntentType, dict]] = {
    # 케어 모드를 "…으로"로 말하는 변형(일상·홈은 modes.py가 "모드" 없이는 모른다고 정했다)
    "돌봄으로 바꿔줘": (IntentType.SET_MODE, {"mode": "care"}),
    "케어로 바꿔줘": (IntentType.SET_MODE, {"mode": "care"}),
    # 주차
    "주차 되는 데로 짜줘": (_SET, _condition("parking", value="주차 되는 데")),
    "주차 조건 빼줘": (_SET, _condition("parking", value="주차", remove=True)),
}
PHRASES = {normalize(p): v for p, v in _RAW.items()}
