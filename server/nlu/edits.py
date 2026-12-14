"""코스 초안 고치기 말(서버 ⑦) → edit_plan. 닫힌 문구만 맞는다(정규화한 발화 전체가 목록과 같을 때).

- "방문 순서 바꿔줘" → reorder, "가는 길에 한 곳 들르자" → add_stop(경유 후보의 첫 곳).
- "들렀다 가자"(근처 찜한 곳 들르기)는 서버 ⑧ 몫이라 넣지 않는다.
- 이름으로 고르기(edit_name): "<이름> 빼줘" → remove_stop, "<이름> 먼저 가자" → reorder(그곳을 맨 앞으로).
  끝말은 닫힌 목록이고, 앞의 이름은 말한 글자 그대로 place 슬롯에 싣는다. 코스의 어느 방문지인지(이름 조회, 모호하면
  되묻기)는 app/revise.py가 초안의 방문지 이름·종류로 정한다. 부정·지시어·조건 말이 이름 자리에 오면 맞지 않는다.
- 결과는 다시 승인이 필요한 새 초안일 뿐이다(확정은 승인 게이트).
"""

import re
from typing import Optional, Tuple

from nlu.normalize import variants, normalize

_REORDER = ("방문 순서 바꿔줘", "방문 순서 바꿔 주세요", "방문 순서를 바꿔줘", "방문 순서를 바꿔 주세요", "방문 순서 바꾸자",
            "순서 바꿔줘", "순서 바꿔 주세요", "순서를 바꿔줘", "순서를 바꿔 주세요", "순서 바꾸자", "순서를 바꾸자",
            "가는 순서 바꿔줘", "가는 순서를 바꿔줘")
_ADD_STOP = ("가는 길에 한 곳 들르자", "가는 길에 한곳 들르자", "가는 길에 한 군데 들르자", "가는 길에 한 곳 들를래",
             "가는 길에 한 군데 들를래", "가는 길에 한 곳 더 들르자", "가는 길에 한 곳 들러 줘", "가는 길에 한 곳 들러줘")
EDIT_PHRASES = {**{normalize(p): "reorder" for p in _REORDER}, **{normalize(p): "add_stop" for p in _ADD_STOP}}


def edit_op(text: str) -> Optional[str]:
    """reorder·add_stop 또는 None(이 문구가 아니다)."""
    for norm in variants(text):
        if norm in EDIT_PHRASES:
            return EDIT_PHRASES[norm]
    return None


# --- 이름으로 고르기 ------------------------------------------------------------------------------

_REMOVE_TAILS = ("빼줘", "빼 주세요", "빼 줄래", "빼자", "빼고 가자", "빼 버려", "안 갈래", "안 갈게", "안 가도 돼",
                 "안 갈 거야", "은 안 갈래")
_FIRST_TAILS = ("먼저 가자", "먼저 가줘", "먼저 가 주세요", "먼저 갈래", "먼저 들르자", "먼저 들를래", "먼저 가고 싶어",
                "부터 가자", "부터 가줘", "부터 가 주세요", "부터 들르자")


def _tail(phrases: Tuple[str, ...]) -> str:
    """끝말 목록 → 글자 사이 띄어쓰기를 가리지 않는 정규식."""
    return "|".join(r"\s*".join(map(re.escape, normalize(p))) for p in sorted(phrases, key=len, reverse=True))


_PARTICLE = r"(?:에는|에선|에서|은|는|을|를|이|가|에|도)?"
_HEAD = r"^\s*(?:(?:코스|일정)에서\s*)?(?P<name>[가-힣A-Za-z0-9][가-힣A-Za-z0-9 ]{0,19}?)\s*" + _PARTICLE + r"\s*"
_END = r"\s*요?\s*[.!?~]*\s*$"
_NAMED = ((re.compile(_HEAD + r"(?:" + _tail(_REMOVE_TAILS) + r")" + _END), "remove_stop"),
          (re.compile(_HEAD + r"(?:" + _tail(_FIRST_TAILS) + r")" + _END), "reorder"))
# 이름 자리에 오면 맞지 않는 낱말: 부정·취소(규칙 층 불변식: 부정이 끼면 고치기로 읽지 않는다), 지시어(무엇인지 모른다),
# 조건 말("실내 빼줘"는 조건 빼기다), 번호(후보 번호와 헷갈린다).
_NOT_NAME_WORDS = {"안", "않", "못", "말고", "말", "아니", "아니고", "아닌", "취소", "그만", "다", "전부", "모두", "그냥",
                   "거기", "여기", "저기", "그곳", "이곳", "저곳", "그거", "이거", "저거", "그것", "이것", "하나", "한", "곳",
                   "순서", "방문", "조건", "실내", "실외", "야외", "비", "시간", "귀가", "도착", "여유", "경유", "경유지"}
_NOT_NAME = re.compile(r"\d|번째|말고|아니|싫|취소")


def edit_name(text: str) -> Optional[Tuple[str, str]]:
    """(op, 말한 이름) 또는 None. op는 remove_stop 또는 reorder. 이름은 띄어쓰기를 걷어 낸 글자다."""
    for pattern, op in _NAMED:
        found = pattern.match(text)
        if found is None:
            continue
        name = found.group("name").strip()
        words = name.split()
        if not words or len(words) > 3 or any(w in _NOT_NAME_WORDS for w in words) or _NOT_NAME.search(name):
            return None
        joined = "".join(words)
        return (op, joined) if len(joined) >= 2 else None
    return None
