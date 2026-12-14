"""처음 코스로 되돌려 달라는 말("처음 짰던 일정으로 되돌려 줘") → revert{first}. rules.py의 고정 문구를 넓힌다.

- 발화 전체가 닫힌 조각으로 나뉠 때만 맞는다. "안 돌아갈래", "되돌리지 마", "처음 코스 뭐였지"는 맞지 않는다.
- 되돌리기는 변경안을 만들 뿐이고 바꾸려면 승인이 따로 필요하다.
- 넣지 않은 말: "처음부터 다시 하자"(새로 짜자는 뜻일 수 있다), "처음 걸로 할래"(첫 번째 후보일 수 있다),
  "처음으로 돌아가자"(출발한 곳일 수 있다), "원래 코스로"(직전 코스와 갈린다). 다음 단계로 넘긴다.
"""

import re

from nlu.normalize import normalize

_LEAD = r"(?:(?:음|아|아니|그럼|그러면|그냥|역시|다시|우리)*)"
_MADE = r"(?:에)?(?:짠|짰던|만든|만들었던|정한|정했던|잡은|잡았던|세운|세웠던|확정한|확정했던)"
_FIRST = r"(?:맨|제일|가장)?(?:처음|최초)"
_UNDO = r"되돌(?:려|려줘|려주세요|려줄래|려놔|려놔줘|려놓자|리자|릴래|릴게)"
_GO = r"돌아(?:가|가자|가줘|갈래|갈게|가죠|갑시다)|돌려(?:줘|주세요|줄래|놔|놔줘)"
_CHANGE = r"바꿔|바꿔줘|바꿔주세요|바꿔줄래|바꾸자|바꿀래|바꿀게"
_DO = r"해|해줘|해주세요|해줄래|하자|할래|할게|가|가자|갈래|갈게"
_FIRST_COURSE = re.compile(
    _LEAD + _FIRST + "(?:(?:" + _MADE + r"(?:그)?)?(?:코스|일정|계획)(?:으로|로|대로)(?:다시)?(?:" + "|".join((_UNDO, _GO, _CHANGE, _DO)) + ")"
    r"|" + _MADE + "대로(?:다시)?(?:" + "|".join((_UNDO, _GO)) + ")"
    r"|(?:상태)?(?:으로|로)(?:다시)?(?:" + _UNDO + "))(?:요)?")
_ASKING_FOR = re.compile(r"줄래(?:요)?$")  # 물음표가 붙어도 부탁인 말


def reverts_to_first(text: str) -> bool:
    norm = normalize(text)
    if len(norm) > 40 or not _FIRST_COURSE.fullmatch(norm):
        return False
    return "?" not in text and "？" not in text or bool(_ASKING_FOR.search(norm))
