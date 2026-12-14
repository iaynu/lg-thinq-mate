"""받아쓰기 힌트(keywords). 장소 이름만, 최대 3개. 가족 호칭은 넣지 않는다(결정).
API는 줄바꿈이나 <, >가 있는 힌트가 하나라도 있으면 요청 전체를 거절하므로 그런 이름은 뺀다."""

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
