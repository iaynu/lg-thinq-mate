"""모드 전환 닫힌 문구(서버 ⑤). 모드 이름 × 끝말로 만든다. 전체가 맞을 때만 규칙이다(rules.CONTROLS가 흡수한다).

여행 모드로 들어가는 말은 start_travel, 나머지는 set_mode{mode}. 일상 모드로 돌아가는 말은 nlu/modes.py가 따로 읽는다.
화면 버튼(PUT /v1/sessions/{id}/mode)과 같은 연산을 부른다: pipeline._set_mode.
"""

from typing import Dict, Tuple

from nlu.normalize import normalize
from schemas import IntentType

_NAMES = {
    "care": ("케어", "돌봄", "care"),
    "content": ("콘텐츠", "컨텐츠", "content"),
    "thinq": ("씽큐", "씽큐 메이트", "thinq", "thinq mate", "씽큐메이트",
              # 음성 인식 표기 변형(닫힌 이름, 발표 전 안정화 2026-12-17). "ThinQ"는 normalize가 소문자로 바꾼다
              "띵큐", "띵큐 메이트", "싱큐", "싱큐 메이트", "thinq 메이트", "씽큐 mate"),
}
# 메이트를 부르는 말(명세 S14 "씽큐 메이트 불러줘", 화면 목록의 "… 불러줘"): 이름 × 부르는 끝말, 전체가 맞을 때만.
# 규칙 전용이다(LLM 지시문은 그대로). 지금은 ThinQ만 둔다.
_CALL_MODES = ("thinq",)
_CALL_ENDINGS = (" 불러줘", " 불러", " 불러 줄래", " 불러 주세요", " 불러주세요")  # 띄어쓰기는 normalize가 지운다(둘 다 적어 둔다)
_TRAVEL_NAMES = ("여행", "나들이", "travel", "트래블", "트레블", "트레벌")  # 화면 이름은 "Travel Mate"(음성 인식 표기 변형 포함)
# "<이름> 메이트<끝말>"(화면 카드 이름 그대로 부르기, 2026-12-22): 모드 이름 표와 같은 끝말, 전체가 맞을 때만. thinq는 위 표에 이미 있다.
_MATE_NAMES = ("care", "content")
_MATE_WORDS = ("메이트", "mate")  # 화면 카드 이름은 "Travel Mate"
_ENDINGS = ("", "로", " 켜줘", " 해줘", " 시작해", " 전환해", "로 바꿔", "로 바꿔줘", "로 전환해", "로 가자", "로 가줘",
            "로 갈래", "로 갈게", "로 바꿀게", "로 넘어가자",
            # 시작 말 변형(주인 승인 2026-12-21, 시연 시작 "하이 메이트, 여행 모드" 점검): 끝말만 늘린다(모드 이름은 그대로)
            " 시작해 줘", " 시작해줘", " 시작해 주세요", " 가자", " 부탁해")


def _phrases() -> Dict[str, Tuple[IntentType, Dict[str, str]]]:
    out: Dict[str, Tuple[IntentType, Dict[str, str]]] = {}
    for mode, names in _NAMES.items():
        for name in names:
            for ending in _ENDINGS:
                out[normalize("%s 모드%s" % (name, ending))] = (IntentType.SET_MODE, {"mode": mode})
    for mode in _CALL_MODES:
        for name in _NAMES[mode]:
            for ending in _CALL_ENDINGS:
                out.setdefault(normalize(name + ending), (IntentType.SET_MODE, {"mode": mode}))
    for mode in _MATE_NAMES:
        for name in _NAMES[mode]:
            for word in _MATE_WORDS:
                for ending in _ENDINGS:
                    out.setdefault(normalize("%s %s%s" % (name, word, ending)), (IntentType.SET_MODE, {"mode": mode}))
    for name in _TRAVEL_NAMES:
        for ending in _ENDINGS:
            out[normalize("%s 모드%s" % (name, ending))] = (IntentType.START_TRAVEL, {})
            for word in _MATE_WORDS:
                out[normalize("%s %s%s" % (name, word, ending))] = (IntentType.START_TRAVEL, {})
    return out


PHRASES = _phrases()
