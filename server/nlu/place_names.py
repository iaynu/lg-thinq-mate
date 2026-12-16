"""장소 이름으로 후보 고르기: 이름 비교 규칙과 별칭 표(travel/fixtures/aliases/place_aliases.json).

- 비교는 normalize()(공백·문장부호 제거, 소문자)를 거친 글자가 정확히 같을 때만 맞는다. 부분 일치는 없다.
- 서버 이름 하나가 맞춰 보는 글자: 이름 그대로, 끝의 "점"(지점)을 뗀 것, 괄호 안 말을 뗀 것, 별칭 표의 별칭.
- 말한 이름은 그대로 먼저 맞춰 보고, 없으면 끝의 조사 하나("으로", "랑" 등)를 떼고 한 번 더 맞춰 본다.
- "1번", "세 번째"처럼 번호로 말한 것은 번호로 읽는다(번호와 이름을 섞어 고를 때: names에 "1번"이 온다).
번호로 바꾸는 일은 서버(app/pipeline.py)가 지금 목록으로 한다. 이 파일은 목록을 모른다.
"""

import json
import re
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional

from nlu.normalize import normalize

ALIASES_PATH = Path(__file__).resolve().parents[1] / "travel" / "fixtures" / "aliases" / "place_aliases.json"

_ORDINALS = {"첫": 1, "한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
RANK_WORD = r"(?:\d{1,2}번(?:째)?|(?:%s)번째)" % "|".join(sorted(_ORDINALS, key=len, reverse=True))
_RANK = re.compile(r"^(?:(?P<num>\d{1,2})번(?:째)?|(?P<ord>%s)번째)$" % "|".join(_ORDINALS))
_PARTICLES = ("으로", "이랑", "하고", "로", "랑", "을", "를", "과", "와", "도", "이", "가", "은", "는")
_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]")


def _load() -> Dict[str, List[str]]:
    data = json.loads(ALIASES_PATH.read_text(encoding="utf-8"))
    return {name: list(aliases) for name, aliases in data["places"].items()}


ALIASES = _load()
_BY_NORM = {normalize(name): aliases for name, aliases in ALIASES.items()}


def match_keys(server_name: str) -> FrozenSet[str]:
    """서버 이름 하나가 맞는 말(정규화한 글자들)."""
    keys = {normalize(server_name), normalize(_BRACKETS.sub(" ", server_name))}
    for key in list(keys):
        if key.endswith("점") and len(key) > 2:
            keys.add(key[:-1])
    for alias in _BY_NORM.get(normalize(server_name), ()):
        keys.add(normalize(alias))
    return frozenset(k for k in keys if k)


# 규칙(nlu/rules.py)이 장소 이름으로 알아보는 말: 별칭 표에 있는 곳의 이름과 별칭. 긴 것부터 맞춘다.
KNOWN = sorted({k for name in ALIASES for k in match_keys(name)}, key=len, reverse=True)


def spoken_rank(name: str) -> Optional[int]:
    """"1번", "세 번째" → 번호. 번호가 아니면 None."""
    m = _RANK.match(normalize(name))
    if not m:
        return None
    return int(m.group("num")) if m.group("num") else _ORDINALS[m.group("ord")]


def spoken_forms(name: str) -> List[str]:
    """말한 이름을 맞춰 볼 글자: 그대로, 그리고 끝의 조사 하나를 뗀 것."""
    norm = normalize(name)
    forms = [norm]
    for particle in _PARTICLES:
        if norm.endswith(particle) and len(norm) - len(particle) >= 2:
            forms.append(norm[:-len(particle)])
            break
    return forms
