"""준비 질문 "어디로 가세요?"(kind destination)에 대한 답(app/prep.py). 질문이 걸려 있을 때만 본다.

- "정해진 곳 없어", "아직 안 정했어" → answer{none}(보기 버튼 "정해진 곳 없어요"와 같은 값).
- "그냥 추천해줘" → recommend(목적지 없이 추천받는 기존 흐름).
- 장소 이름("두물머리", "두물머리로 가자", "양평 두물머리요") → set_destination{place}. 끝말은 닫힌 목록이고 이름은
  말한 글자 그대로다(어느 곳인지는 서버가 목적지 조회로 정한다). 시각이 함께 있으면("두물머리 3시까지") 규칙으로
  나누지 않고 다음 단계(LLM)에 넘긴다. 부정·지시어·짧은 답("응", "아니")은 이름으로 보지 않는다.
"""

import re
from typing import Any, Dict, Optional, Tuple

from nlu.normalize import normalize, variants
from nlu.recommends import asks_recommendation
from nlu.replies import is_question, reply_kind
from nlu.times import spoken_times
from schemas import IntentType, PendingQuestion

NO_DESTINATION = {normalize(p) for p in (
    "정해진 곳 없어", "정해진 곳 없어요", "정한 곳 없어", "정한 데 없어", "아직 안 정했어", "안 정했어", "아직 몰라",
    "목적지 없어", "목적지는 없어", "목적지 없이", "목적지 없이 갈래", "딱히 없어", "그런 거 없어", "없어", "없어요",
)}
_VERB = ("가자", "가 줘", "가줘", "갈래", "갈게", "가고 싶어", "가려고", "가 주세요", "가요", "갑시다", "가려고 해")
_POLITE = ("이요", "요", "입니다", "이에요", "예요")


def _alts(phrases) -> str:
    return "|".join(r"\s*".join(map(re.escape, normalize(p))) for p in sorted(phrases, key=len, reverse=True))


_PLACE = re.compile(
    r"^\s*(?P<name>[가-힣A-Za-z0-9][가-힣A-Za-z0-9 ]{0,29}?)\s*"
    r"(?:(?:(?:으로|로|에|까지)\s*(?:" + _alts(_VERB) + r"))|(?:" + _alts(_POLITE) + r"))?\s*[.!?~]*\s*$")
_NOT_NAME_WORDS = {"안", "않", "못", "말고", "아니", "아니고", "아닌", "취소", "그만", "거기", "여기", "저기", "그곳",
                   "이곳", "아무", "아무데나", "몰라", "모르겠어", "글쎄", "음", "어", "네", "응", "예", "아니요", "잠깐"}
_NOT_NAME = re.compile(r"말고|아니|싫|취소|몰라|모르|없어|없이|추천|그만")
_MAX_WORDS = 4


def destination_answer(text: str, pending: Optional[PendingQuestion]) -> Optional[Tuple[IntentType, Dict[str, Any]]]:
    """(의도, 슬롯) 또는 None(이 질문의 답으로 보지 않는다)."""
    if pending is None or pending.kind != "destination":
        return None
    if any(n in NO_DESTINATION for n in variants(text)):
        return IntentType.ANSWER, {"value": "none"}
    if asks_recommendation(re.sub(r"^\s*(?:그냥|일단|아무거나|아무 데나)\s*", "", text)):
        return IntentType.RECOMMEND, {}
    # 짧은 답은 승인 질문에서만 답이 되는 말("그걸로 바꿔 줘", "원래대로 하자")까지 이름에서 뺀다
    if is_question(text) or any(reply_kind(text, True, r) is not None for r in (True, False)) or spoken_times(text):
        return None
    found = _PLACE.match(text)
    if found is None:
        return None
    name = " ".join(found.group("name").split())
    words = name.split()
    if not words or len(words) > _MAX_WORDS or any(w in _NOT_NAME_WORDS for w in words) or _NOT_NAME.search(name):
        return None
    return (IntentType.SET_DESTINATION, {"place": name}) if len(name.replace(" ", "")) >= 2 else None
