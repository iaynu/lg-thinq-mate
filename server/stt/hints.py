"""받아쓰기 힌트(keywords). 장소 이름만, 최대 3개. 가족 호칭은 넣지 않는다(결정).
API는 줄바꿈이나 <, >가 있는 힌트가 하나라도 있으면 요청 전체를 거절하므로 그런 이름은 뺀다.

prompt_text는 받아쓰기 prompt 문구(STT_PROMPT 또는 기본 문구) 뒤에 이 서비스에서 자주 나오는 말(호출어·화면 보기 이름·
여행 용어)과 지금 힌트 장소 이름을 붙인다(STT 오인식 보정 작업 B, 2026-12-21). 글자 수는 PROMPT_MAX_CHARS로 묶는다."""

from typing import Iterable, List

MAX_HINTS = 3
MAX_HINT_CHARS = 40  # 장소 이름으로 보기 어려운 긴 글은 뺀다


def clean(names: Iterable[str]) -> List[str]:
    """앞선 순서를 지키며 같은 이름은 하나만 넣고 3개에서 자른다."""
    hints: List[str] = []
    for name in names:
        if not isinstance(name, str):
            continue
        if any(ch in name for ch in "<>\r\n") or any(ord(ch) < 32 for ch in name):
            continue
        name = name.strip()
        if not name or len(name) > MAX_HINT_CHARS or name in hints:
            continue
        hints.append(name)
        if len(hints) == MAX_HINTS:
            break
    return hints


# 자주 나오는 말: 호출어, 화면 보기 이름(web/demo/flow.js), 여행 용어. 받아쓰기가 비슷한 소리를 이 글자로 적게 돕는다.
TERMS = ("하이 메이트", "여행 모드", "코스", "경유지", "출발", "귀가", "찜", "맛집 중심", "느긋한 휴식", "문화와 산책",
         "바다와 자연", "즉흥 여행", "혼자", "친구와", "가족과")
PROMPT_MAX_CHARS = 400


def prompt_text(base: str, names: Iterable[str]) -> str:
    """base 뒤에 자주 나오는 말과 장소 이름(clean으로 거른 것)을 붙인 prompt. 넘치면 장소 이름부터 덜어 낸다."""
    base = (base or "").strip()
    terms = "자주 나오는 말: " + ", ".join(TERMS) + "."
    places = clean(names)
    while True:
        tail = " 장소: " + ", ".join(places) + "." if places else ""
        text = " ".join(part for part in (base, terms) if part) + tail
        if len(text) <= PROMPT_MAX_CHARS or not places:
            return text[:PROMPT_MAX_CHARS]
        places = places[:-1]
