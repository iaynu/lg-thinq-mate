"""LLM이 낸 장소 종류·추천 범위·여유를 발화와 맞춰 본다. llm.py의 검증에서만 쓴다.

조사는 앞 글자의 받침과 맞을 때만 뗀다("카페로" → "카페", "산책로"는 그대로). 값은 늘 발화에 있는 글자의 일부다.
"""

import re
from typing import List, Optional, Tuple

from nlu.normalize import normalize

# --- 조사 ---------------------------------------------------------------------------

# 조사처럼 끝나지만 그 자체가 장소 말인 것
_NOUN_ENDING = re.compile(r"(?:사우나|한과|다과|놀이|어린이|번화가|무인도|콘도|도로|미로)$")
_AFTER_BATCHIM = ("으로", "이랑", "이나", "은", "을", "과", "이")
_AFTER_VOWEL = ("로", "랑", "나", "는", "를", "와", "가")
_AFTER_ANY = ("에서", "까지", "하고", "에", "만", "도")
_JOINING = ("이랑", "랑", "하고", "이나", "나", "와", "과", "도")  # 여럿을 이어 말할 때 쓰는 조사
_JOIN_WORD = ("그리고", "또는", "아니면", "혹은", "및")
_NAME_PARTICLES = ("으로", "까지", "에서", "에")  # 장소 이름에서는 이름의 일부일 수 없는 것만 뗀다("을지로"의 "로"는 둔다)


def _batchim(char: str) -> Optional[int]:
    return (ord(char) - 0xAC00) % 28 if "가" <= char <= "힣" else None


def _particle(word: str, allowed=_AFTER_BATCHIM + _AFTER_VOWEL + _AFTER_ANY) -> str:
    """낱말 끝의 조사. 없으면 ""."""
    if _NOUN_ENDING.search(word):
        return ""
    for particle in sorted(allowed, key=len, reverse=True):
        stem = word[:-len(particle)]
        if not stem or not word.endswith(particle):
            continue
        final = _batchim(stem[-1])
        if (particle in _AFTER_ANY or (particle in _AFTER_BATCHIM and final)
                or (particle in _AFTER_VOWEL and (final == 0 or (particle == "로" and final == 8)))):  # 8: 받침 ㄹ
            return particle
    return ""


def _strip(value: str, allowed=_AFTER_BATCHIM + _AFTER_VOWEL + _AFTER_ANY) -> str:
    """끝의 조사를 뗀다. 한 글자 조사는 남는 말이 두 글자 이상일 때만 뗀다("절로"인지 "도로"인지 모른다)."""
    while True:
        last = value.split(" ")[-1]
        particle = _particle(last, allowed)
        if not particle or len(last) - len(particle) + len(particle) // 2 < 2:
            return value
        value = value[:-len(particle)]


# --- 장소 종류 ------------------------------------------------------------------------

# 실내·실외는 담을 조건 키가 없다. place_type에 넣으면 엔진이 모든 장소를 위반으로 본다.
_IN_OR_OUT = re.compile(r"실내|실외|야외|옥외")
# 어떤 곳인지 꾸미기만 하는 말. 장소 종류가 아니다("조용한", "가까운 곳", "앉을 데").
_NOT_A_KIND = re.compile(r"(?:(?:곳|데|장소)(?:으로|로|을|를|은|는|이|가|에|에서|도)?|한|쁜|까운|거운|러운|로운|있는|없는|좋은|싼|바깥|^밖)$")
_EXCLUDED = r"(?:은|는|이|가|을|를|도)?(?:말고|빼|제외|아니(?!면)|아닌|싫|별로)"


def says_in_or_out(text: str, place: Optional[str]) -> bool:
    """실내·실외를 조건으로 말했는가. 장소 이름에 든 것("실내 빙상장으로 가자")은 뺀다."""
    return bool(_IN_OR_OUT.search(text.replace(place, " ") if place and not _IN_OR_OUT.fullmatch(place) else text))


def is_generic_place(value: str) -> bool:
    """이름도 종류도 아닌 말("들를 곳", "볼 데")."""
    return bool(_NOT_A_KIND.search(_strip(value.strip())))


def place_kinds(value: str) -> List[str]:
    """"수목원이나 미술관으로" → ["수목원", "미술관"]. 장소 종류가 아닌 말이 섞이면 빈 목록."""
    kinds = []  # type: List[str]
    for piece in re.split(r"[,./·]", value):
        kind, words = [], piece.split()  # type: List[str], List[str]
        for i, word in enumerate(words):
            joined = _particle(word, _JOINING) if i < len(words) - 1 else ""  # 뒤에 말이 더 있어야 잇는 조사다
            if word not in _JOIN_WORD:
                kind.append(word[:-len(joined)] if joined else word)
            if joined or word in _JOIN_WORD:
                kinds.append(" ".join(kind))
                kind = []
        kinds.append(" ".join(kind))
    kinds = [_strip(k) for k in kinds if k]
    return [] if any(_NOT_A_KIND.search(k) for k in kinds) else list(dict.fromkeys(kinds))


def is_excluded(kind: str, text: str) -> bool:
    """발화에서 빼 달라고만 말한 종류인가("전시 말고 공원"의 "전시")."""
    kind, norm = re.escape(normalize(kind)), normalize(text)
    return len(re.findall(kind + _EXCLUDED, norm)) >= len(re.findall(kind, norm))


# --- 추천 범위 ------------------------------------------------------------------------

_AREAS = {
    "on_route": r"가는\s?(?:길|도중|김)|가면서|가다가|지나는\s?길|도중에|중간에|들러|들렀|들렸|들를|들르|경유|거쳐",
    "near_destination": r"근처|주변|부근|인근|근방|일대",
}
_AREA_TAIL = re.compile(r"\s*(?:%s)(?:\s?(?:에|에서|으로|로|쪽|쪽으로))?$" % "|".join(_AREAS.values()))
_AREA_ONLY = re.compile(r"(?:%s)(?:에|에서|으로|로|쪽|쪽으로)?(?:들를|있는|갈)?(?:만한)?(?:곳|데|장소)?"
                        % "|".join(_AREAS.values()).replace(r"\s?", ""))


def area_is_spoken(area: str, text: str) -> bool:
    wanted = _AREAS if area == "both" else (area,)
    return all(re.search(_AREAS[a], text) for a in wanted)


def area_after(place: str, text: str) -> Optional[str]:
    """장소 이름 바로 뒤에 말한 범위("강릉 가는 길로", "강릉 근처에")."""
    for area, cue in _AREAS.items():
        if re.search(re.escape(place) + r"\s?(?:으로|로|에)?\s?(?:%s)" % cue, text):
            return area
    return None


def is_only_area(value: str) -> bool:
    """범위만 말한 표현("가는 길에", "그 근처")."""
    return bool(_AREA_ONLY.fullmatch(re.sub(r"^(?:그|거기)", "", normalize(value))))


def split_place(value: str) -> Tuple[str, Optional[str]]:
    """"강릉 근처" → ("강릉", "near_destination"), "강릉으로" → ("강릉", None)."""
    tail = _AREA_TAIL.search(value)
    if tail is None or not value[:tail.start()].strip():
        return _strip(value.strip(), _NAME_PARTICLES), None
    area = next(a for a, cue in _AREAS.items() if re.search(cue, tail.group(0)))
    return _strip(value[:tail.start()].strip(), _NAME_PARTICLES), area


# --- 여유 ----------------------------------------------------------------------------

# 여유를 아예 두지 않겠다는 말. "여유가 없어서 걱정이야" 같은 형편 설명은 맞지 않는다.
_NO_MARGIN = re.compile(r"여유(?:\s?시간)?(?:은|는|이|가|을|를|도)?\s?(?:(?:아예|전혀|하나도|굳이|따로)\s?)?"
                        r"(?:없어도|없이(?!는)|없애(?!지)|없는\s?(?:걸로|거로|게)|필요\s?(?:는\s?)?없|안\s?(?:둬|두|남겨|줘|잡아)|"
                        r"(?:두|남기|잡)지\s?(?:마|말|않)|빼(?!지))")


def says_no_margin(text: str) -> bool:
    return bool(_NO_MARGIN.search(text))
