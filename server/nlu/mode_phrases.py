"""모드 전환 닫힌 문구(서버 ⑤). 모드 이름 × 끝말로 만든다. 전체가 맞을 때만 규칙이다(rules.CONTROLS가 흡수한다).

여행 모드로 들어가는 말은 start_travel, 나머지는 set_mode{mode}. 일상 모드로 돌아가는 말은 nlu/modes.py가 따로 읽는다.
화면 버튼(PUT /v1/sessions/{id}/mode)과 같은 연산을 부른다: pipeline._set_mode.
"""

from typing import Dict, Tuple

from nlu.normalize import normalize
from schemas import IntentType

_NAMES = {
    "care": ("케어", "돌봄"),
    "content": ("콘텐츠", "컨텐츠"),
    "thinq": ("씽큐", "씽큐 메이트", "thinq", "thinq mate", "씽큐메이트"),
}
_TRAVEL_NAMES = ("여행", "나들이")
_ENDINGS = ("", "로", " 켜줘", " 해줘", " 시작해", " 전환해", "로 바꿔", "로 바꿔줘", "로 전환해", "로 가자", "로 가줘",
            "로 갈래", "로 갈게", "로 바꿀게", "로 넘어가자")


def _phrases() -> Dict[str, Tuple[IntentType, Dict[str, str]]]:
    out: Dict[str, Tuple[IntentType, Dict[str, str]]] = {}
    for mode, names in _NAMES.items():
        for name in names:
            for ending in _ENDINGS:
                out[normalize("%s 모드%s" % (name, ending))] = (IntentType.SET_MODE, {"mode": mode})
    for name in _TRAVEL_NAMES:
        for ending in _ENDINGS:
            out[normalize("%s 모드%s" % (name, ending))] = (IntentType.START_TRAVEL, {})
    return out


PHRASES = _phrases()
