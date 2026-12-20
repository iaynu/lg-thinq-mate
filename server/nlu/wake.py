"""호출어(하이 메이트) 떼기. 받아쓰기가 호출어까지 적어 보내면("하이 메이트, 여행 모드") 앞의 호출어를 떼고 나머지를 읽는다.

받아쓰기가 흔히 틀리는 모양을 허용한다(STT 오인식 보정 작업 B, 2026-12-21): 하이·헤이·hi·hey 뒤에 메이트·메이드·매이트·
매이드·메잇·mate(뒤에 "야"도), 사이 띄어쓰기·문장부호는 있어도 없어도 된다. 발화 맨 앞에서만 뗀다(가운데의 "메이트"는 그대로).
호출어만 말했으면 빈 글이 된다(읽을 말이 없다: 부르는 쪽이 되묻는다).
"""

import re

_GREETING = r"(?:하이|헤이|hi|hey)"
_NAME = r"(?:메이트|메이드|매이트|매이드|메잇|mate)"
# 호출어 뒤에 바로 글자가 붙으면(예: "하이 메이트님") 호출어로 보지 않는다. 다만 받아쓰기가 시작 말을 모두 붙여 적은
# "하이메이트여행모드"는 뗀다(주인 승인 2026-12-21): 뒤가 바로 "여행 모드"·"나들이 모드"일 때만이다.
_GLUED_START = r"(?=(?:여행|나들이)\s*모드)"
_WAKE = re.compile(r"^\s*%s[\s,.!~·]*%s(?:야|아)?(?:(?![가-힣A-Za-z0-9])|%s)[\s,.!?~·]*" % (_GREETING, _NAME, _GLUED_START),
                   re.IGNORECASE)


def strip_wake(text: str) -> str:
    """맨 앞 호출어를 뗀 글. 호출어가 없으면 그대로."""
    if not text:
        return text
    found = _WAKE.match(text)
    return text[found.end():] if found else text


def is_only_wake(text: str) -> bool:
    return bool(text and text.strip()) and not strip_wake(text).strip()
