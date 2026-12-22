"""코스 초안 고치기 말(서버 ⑦) → edit_plan. 닫힌 문구만 맞는다(정규화한 발화 전체가 목록과 같을 때).

- "방문 순서 바꿔줘" → reorder, "가는 길에 한 곳 들르자" → add_stop(경유 후보의 첫 곳).
- "들렀다 가자"(근처 찜한 곳 들르기)는 서버 ⑧ 몫이라 넣지 않는다. 방문지 빼기는 이번 범위 밖이다.
- 결과는 다시 승인이 필요한 새 초안일 뿐이다(확정은 승인 게이트).
"""

import re
from typing import Any, Dict, Optional

from nlu.normalize import variants, normalize

_REORDER = ("방문 순서 바꿔줘", "방문 순서 바꿔 주세요", "방문 순서를 바꿔줘", "방문 순서를 바꿔 주세요", "방문 순서 바꾸자",
            "순서 바꿔줘", "순서 바꿔 주세요", "순서를 바꿔줘", "순서를 바꿔 주세요", "순서 바꾸자", "순서를 바꾸자",
            "가는 순서 바꿔줘", "가는 순서를 바꿔줘")
_ADD_STOP = ("가는 길에 한 곳 들르자", "가는 길에 한곳 들르자", "가는 길에 한 군데 들르자", "가는 길에 한 곳 들를래",
             "가는 길에 한 군데 들를래", "가는 길에 한 곳 더 들르자", "가는 길에 한 곳 들러 줘", "가는 길에 한 곳 들러줘")
# 말 범위 측정(2026-12-21)에서 놓친 말투. 이름 없는 경유지 더하기는 경유 후보의 첫 곳(서버 _pick_via)이다.
_REORDER += ("순서 다시 짜줘", "순서 다시 짜 줘", "방문 순서 다시 짜줘", "순서 새로 짜줘",  # 코스 추천 구간 말 점검(2026-12-22)
             "순서 좀 바꿔줘", "순서 좀 바꿔 주세요", "방문 순서 좀 바꿔줘", "가는 순서 좀 바꿔줘")
_ADD_STOP += ("한 곳 더 넣어줘", "한 곳 더 넣어 주세요", "한 곳만 더 넣어줘", "한 곳만 더 넣어 주세요", "한 군데 더 넣어줘",
              "한 곳 더 추가해줘", "한 곳 더 추가해 주세요", "경유지 하나 추가해줘", "경유지 하나 추가해 주세요",
              "경유지 추가해줘", "경유지 하나 더 넣어줘", "한 곳 더 끼워줘", "한 곳 더 끼워 줄래", "한 곳 더 끼워 넣어줘",
              "추가 한 곳만", "한 곳 추가해줘")
# 빠른 순서(1.6 fastest, 인자 없음): 남은 방문지를 가장 빠른 순서로 다시 짠다
_FASTEST = ("빠른 순서로 바꿔줘", "빠른 순서로 바꿔 주세요", "빠른 순서로 해줘", "제일 빠른 순서로 바꿔줘", "가장 빠른 순서로 바꿔줘",
            "빠른 순서로 다시 짜줘", "빠른 길 순서로 바꿔줘")
EDIT_PHRASES = {**{normalize(p): "reorder" for p in _REORDER}, **{normalize(p): "add_stop" for p in _ADD_STOP},
                **{normalize(p): "fastest" for p in _FASTEST}}

# 이름을 말한 경유지 더하기("황리단길도 넣어 줘", "카페 하나 더 넣어 줘", "중간에 서점도 하나 넣어 줘"). 이름은 서버가 경유
# 후보에서 찾는다(못 찾으면 "그 곳을 찾지 못했어요"). "들르자"·"들렀다 가자"는 근처 제안(서버 ⑧)과 겹쳐 넣지 않는다.
# 빼기·바꾸기("빼 줘", "대신")는 서버 연산이 아직 없어 넣지 않는다(remove_stop은 "지금은 할 수 없어요").
_ADD_NAMED = re.compile(
    r"^(?:중간에)?(?P<name>[가-힣A-Za-z0-9]{2,12}?)(?:도|을|를)?(?:하나|한곳|한군데)?(?:더)?(?:중간에)?"
    r"(?:넣어줘|넣어주세요|넣어줄래|넣자|추가해줘|추가해주세요|추가해|추가|끼워넣어줘|끼워넣어|끼워줘)$"
    # "월정교도 가자"(음성 점검 2차 2026-12-22): 조사 "도"가 꼭 있을 때만(이름 + "도" + 가자·갈래·가줘). "…로 가자"는 목적지 말이라 아니다
    r"|^(?P<also>[가-힣A-Za-z0-9]{2,12}?)도(?:가자|갈래|가줘)$")
_NOT_A_NAME = re.compile(r"한곳|한군데|경유지|거기|여기|저기|그거|이거|저거|그걸|이걸|저걸|그곳|이곳|하나|아무|다른|다시|말고|빼|안|"
                         r"아니|못|없|그리고|그렇게|전부|모두|다같이|후보|여행|코스|목록")  # 섞인 답·후보 담기 말은 이름이 아니다


# 방문지 빼기(remove_stop, 2026-12-21 주인 결정). 이름이나 "두 번째 곳"을 말한 닫힌 모양만 받는다. 결과는 다시 승인이 필요한
# 새 초안이고, 서버가 남은 방문지에서 이름·순번을 찾는다(없으면 아무것도 바꾸지 않고 다시 말해 달라고 한다).
# "거기·그거·그 카페"(가리키는 곳을 모른다), "마지막 곳", 숫자 "2번"(후보 번호와 헷갈린다), "취소해"(거절과 가깝다),
# 조건 말("주차는 빼 줘"는 조건 지우기)은 받지 않는다.
_REMOVE_VERB = (r"(?:이번엔|이번에는|좀)?(?:빼줘|빼주세요|빼줄래|빼자|빼|뺄게|뺄래|빼고가자|빼고가|빼고나머지만가|빼고나머지만가자|"
                r"빼고나머지는다가|지워줘|지워주세요|지워|없애줘|없애주세요|없애|생략할래|생략하자|생략해줘|생략해|"
                r"제외해줘|제외해주세요|제외해|건너뛰어줘|건너뛰자|건너뛸래|안가도돼|안갈래)")
_REMOVE_NAMED = re.compile(r"^(?P<name>[가-힣A-Za-z0-9]{2,12}?)(?:은|는|을|를|이|가)?(?:만)?" + _REMOVE_VERB + r"$")
_REMOVE_RANK = re.compile(r"^(?P<ord>첫|두|세|네|다섯)번째(?:곳|장소|방문지)(?:은|는|을|를|이|가)?" + _REMOVE_VERB + r"$")
_RANKS = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
_NOT_A_STOP = re.compile(_NOT_A_NAME.pattern.replace("빼|", "") + r"|나머지|번|마지막|중간|들르는|주차|조건|실내|야외|우산|"
                         r"시간|귀가|도착|분위기|동행|반려|유모차|휠체어|날씨|예산|운전|고속도로|통행료|취소")
_POINTING = ("그", "저", "이", "아", "그럼")  # 맨 앞 낱말이 이것이면 가리키는 말이다("그 카페 지워", "아 그거 빼 줘")


def named_remove_stop(text: str) -> Optional[Dict[str, Any]]:
    """방문지 빼기 슬롯({"op": "remove_stop", "place": 이름} 또는 {"op": "remove_stop", "rank": n}) 또는 None.
    부르는 쪽(nlu/understand.py)이 named_add_stop과 같은 조건(열린 초안, 다른 질문 없음, 다른 규칙이 모두 맞지 않음)에서만 부른다."""
    if "?" in text or len(text) > 30 or text.split()[:1] and text.split()[0] in _POINTING:
        return None
    for norm in variants(text):
        ranked = _REMOVE_RANK.match(norm)
        if ranked:
            return {"op": "remove_stop", "rank": _RANKS[ranked.group("ord")]}
        found = _REMOVE_NAMED.match(norm)
        if found and not _NOT_A_STOP.search(found.group("name")):
            return {"op": "remove_stop", "place": found.group("name")}
    return None


def edit_slots(text: str) -> Optional[Dict[str, Any]]:
    """닫힌 문구의 edit_plan 슬롯({"op": …}) 또는 None."""
    op = edit_op(text)
    return {"op": op} if op is not None else None


def named_add_stop(text: str) -> Optional[Dict[str, Any]]:
    """이름을 말한 경유지 더하기 슬롯({"op": "add_stop", "place": 이름}) 또는 None. 부르는 쪽(nlu/understand.py)이
    열린 변경안(코스 초안)이 있고 다른 질문이 걸려 있지 않으며 다른 규칙이 모두 맞지 않을 때만 부른다(후보 화면의 "전부 넣어 줘"·"황리단길 담아줘"는
    후보 고르기, 준비 질문의 "맛집 추가해 줘"는 그 질문의 답이다)."""
    if "?" in text or len(text) > 30:
        return None
    for norm in variants(text):
        found = _ADD_NAMED.match(norm)
        name = found and (found.group("name") or found.group("also"))
        if found and not _NOT_A_NAME.search(name):
            return {"op": "add_stop", "place": name}
    return None


def edit_op(text: str) -> Optional[str]:
    """reorder·add_stop 또는 None(이 문구가 아니다)."""
    for norm in variants(text):
        if norm in EDIT_PHRASES:
            return EDIT_PHRASES[norm]
    return None
