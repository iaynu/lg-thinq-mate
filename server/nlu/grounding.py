"""LLM이 낸 장소 종류·추천 범위·여유·번호를 발화와 맞춰 본다. llm.py의 검증에서만 쓴다.

조사는 앞 글자의 받침과 맞을 때만 뗀다("카페로" → "카페", "산책로"는 그대로). 값은 늘 발화에 있는 글자의 일부다.
"""

import re
from typing import List, Optional, Set, Tuple

from nlu.normalize import normalize

# --- 조사 ---------------------------------------------------------------------------

# 조사처럼 끝나지만 그 자체가 장소 말인 것
_NOUN_ENDING = re.compile(r"(?:사우나|한과|다과|놀이|어린이|번화가|무인도|콘도|도로|미로|레스토랑|화랑|기와|마리나|아레나|떡볶이)$")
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
_EITHER_WAY = re.compile(r"(?:실내|실외|야외|옥외)[^,.]{0,12}(?:상관|관계)\s?없")  # "실내든 야외든 상관없어"는 조건이 아니다
_GENERIC = r"(?:곳|데|장소)(?:으로|로|을|를|은|는|이|가|에|에서|도)?"
# 어떤 곳인지 꾸미기만 하는 말. 장소 종류가 아니다("조용한", "가까운 곳", "앉을 데").
_NOT_A_KIND = re.compile(r"(?:" + _GENERIC + r"|한|쁜|까운|거운|러운|로운|있는|없는|좋은|싼|바깥|^밖)$")
_EXCLUDED = r"(?:은|는|이|가|을|를|도)?(?:말고|빼|제외|아니(?!면)|아닌|싫|별로)"


def says_in_or_out(text: str, place: Optional[str]) -> bool:
    """실내·실외를 조건으로 말했는가. 장소 이름에 든 것("실내 빙상장으로 가자")은 뺀다."""
    text = _EITHER_WAY.sub(" ", text)
    return bool(_IN_OR_OUT.search(text.replace(place, " ") if place and not _IN_OR_OUT.fullmatch(place) else text))


def is_generic_place(value: str) -> bool:
    """이름도 종류도 아닌 말("들를 곳", "볼 데", "집"). split_place를 거친 값을 받는다."""
    return bool(re.search(r"(?:%s|^바깥|^밖|^집)$" % _GENERIC, value) or _IN_OR_OUT.fullmatch(value))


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
    "on_route": r"가는\s?(?:길|도중|김|중에|중간)|이동\s?(?:중에|하면서)|가면서|가다가|지나는\s?길|도중에|중간에|들러|들렀|들렸|들를|들르|경유|거쳐",
    "near_destination": r"근처|주변|부근|인근|근방|일대|가까이|가까운",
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


# --- 여행 시작 -------------------------------------------------------------------------

# 여행을 시작하자는 말에 있을 수 없는 말. 하나라도 있으면 LLM이 start_travel을 골라도 버린다(반대로 알아듣지 않게).
_NOT_START = re.compile(r"꺼|끄|끝|끊|종료|그만|마치|마칠|중단|중지|멈추|멈춰|취소|해제|나가|나갈|나와|됐|싫|"
                        r"않(?!은\s?곳|은\s(?:데|동네|장소|거리))|(?<![가-힣])못|말고|말자|지\s*마|나중|다음에|"
                        r"일상(?:\s?모드|으로)|케어|(?<![가-힣])안\s")
# 놀러 나가는 말. "-러"(놀러, 바람 쐬러)나 나들이·밖으로가 바로 앞에 있다. "여행 모드 나갈래", "이제 나가자"는 맞지 않는다.
_GOING_OUT = (r"(?:[가-힣]+러|(?:나들이|소풍|드라이브|외출|산책|피크닉|캠핑)(?:를|을|나|이나|도)?|(?:밖|바깥|교외|야외)(?:에|으로|로)%s)"
              r"\s*(?:(?:좀|한번|한\s번|같이|함께|잠깐|잠시|슬슬|오늘|지금)\s*)*나(?:가|갈|와)")
_READY = re.compile(r"(?:준비|시간|때)(?:가|는|도)?\s?(?:다\s?)?됐")
_ROUND_TRIP = re.compile(r"(?:갔다|다녀|들렀다|놀다)(?!\s?(?:왔|온))")


def refuses_to_start(text: str, place: Optional[str]) -> bool:
    """여행을 끝내거나 모드를 나가거나 가지 않겠다는 말이 있는가."""
    going_out = _GOING_OUT % ("|" + re.escape(place) + r"(?:에|으로|로)" if place else "")
    text = re.sub(going_out, " ", _READY.sub(" ", text))
    if place:
        text = re.sub(r"\S+\s?말고\s*(?=%s)" % re.escape(place), "", text).replace(place, " ")  # "속초 말고 강릉으로"
    return bool(_NOT_START.search(text))


def is_round_trip(text: str) -> bool:
    """다녀오자는 말인가("강릉 갔다가 집에 오자"). "갔다 왔으니 집에 가자"는 아니다."""
    return bool(_ROUND_TRIP.search(text))


# --- 후보 번호와 순서 ------------------------------------------------------------------

_NUMBERS = {"첫": 1, "한": 1, "일": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "삼": 3, "네": 4, "넷": 4, "사": 4, "다섯": 5, "오": 5}
_RANK = re.compile(r"(?<!\d)(\d{1,2})\s*(?:번|순위)|(첫|한|두|세|네|다섯)\s*번\s*째|(?<![가-힣])(첫|둘|셋|넷|다섯)\s?째|"
                   r"(?<![가-힣])(일|삼|사|오)\s?(?:번(?!\s?째)|순위)")  # "이번"은 2번인지 이번인지 몰라 뺀다
_LISTED = re.compile(r"(?<!\d)(\d{1,2})(?=\s*(?:,|이랑|랑|하고|과|와)\s*\d{1,2}\s*번)")  # "1이랑 3번"
_ITEM = r"(?:거|것|걸|건|곳|데|후보|장소|집|추천)"
_TOLD = r"(?:(?:나온|말한|추천한|소개한|(?:말해|알려|추천해|보여|소개해|읽어|불러)\s?준)\s?)?"
_TOP = re.compile(r"(?:맨|제일|가장)\s?(?:위|앞)(?!\s?자리)|(?<![가-힣])첫\s?" + _ITEM)
_FIRST = re.compile(r"처음\s?(?:에\s?)?" + _TOLD + _ITEM)
_LAST = re.compile(r"마지막|(?:맨|제일|가장)\s?(?:끝|뒤|아래|밑)")
_TOP_N = re.compile(r"(?:앞|위)(?:에|의|에서)?\s?(?:있는\s?)?(두|세|네|\d)\s?(?:개|곳|군데)")
_ALL = re.compile(r"전부|모두|(둘|셋|넷)\s?다|다\s?(?:넣|갈|가자|골라|선택)")
# 처음 것이 후보인지 코스인지 갈리는 말("처음 걸로 되돌려", "처음 걸로 바꿔"). 이때 "처음"은 번호의 근거가 아니다.
_COURSE_OR_UNDO = re.compile(r"되돌|돌아|돌려|원래|이전|아까|코스|일정|계획|바꿔|바꾸|바꿀")


def spoken_ranks(text: str, count: int) -> Set[int]:
    """발화에 나온 후보 번호. 순서로 말한 것("맨 위", "처음 나온 데", "마지막")도 센다."""
    found = {int(words[0]) if words[0] else _NUMBERS["".join(words)] for words in _RANK.findall(text)}
    found |= {int(n) for n in _LISTED.findall(text)}
    if _TOP.search(text) or (_FIRST.search(text) and not _COURSE_OR_UNDO.search(text)):
        found.add(1)
    if count and _LAST.search(text):
        found.add(count)
    for n in _TOP_N.findall(text):
        found |= set(range(1, (int(n) if n.isdigit() else _NUMBERS[n]) + 1))
    return found


def ranks_are_spoken(ranks: List[int], text: str, count: int) -> bool:
    every = _ALL.search(text)
    if every and set(ranks) == set(range(1, count + 1)) and _NUMBERS.get(every.group(1) or "", count) == count:
        return True  # "둘 다"는 후보가 둘일 때만 전부다
    return set(ranks) <= spoken_ranks(text, count)


_PARKING = re.compile(r"주차|파킹|(?<![가-힣])차\s?(?:를\s?)?(?:좀\s?)?(?:댈|대기|세울|세우기)")


def says_parking(text: str) -> bool:
    return bool(_PARKING.search(text))
