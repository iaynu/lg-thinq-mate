"""분위기(조건 키 mood) → 엔진 취향(TasteProfile) 표.

mood는 판정 조건이 아니다. checks에 나오지 않고 추천 순위의 취향 점수와 추천 이유만 바꾼다.
업종 이름은 travel/engine/policy.py의 체류 기본값과 fixture에 있는 것이고, 가중치는 팀이 정한 임시 값이다.
한 분위기의 업종 최댓값과 태그 합은 1 이하로 둔다(점수가 잘리면 이유에 적은 것이 점수에 다 들어가지 않는다).
mood는 값 하나 또는 목록이다(계약 1.5.3, 저장 순서는 schemas.MOOD_VALUES = 이 표의 순서). 여러 분위기는 같은 업종·
태그의 가중치 중 큰 값을 쓴다(더하지 않는다. 그래서 위 상한이 그대로 지켜진다).
"""

from typing import Any, Dict, List, NamedTuple, Optional

from travel.engine import TasteProfile


class Mood(NamedTuple):
    label: str
    categories: Dict[str, float]
    tags: Dict[str, float]


MOODS = {
    "relaxed": Mood("느긋한 휴식", {"카페": 0.5}, {"walking_light": 0.3}),
    "food": Mood("맛집", {"식당": 0.5, "빵집": 0.5, "시장": 0.4, "카페": 0.3}, {"베이커리": 0.3}),
    "view": Mood("풍경·산책", {"산책": 0.5, "공원": 0.5, "해변": 0.5}, {"강변 전망": 0.3, "산책": 0.2}),
    "culture": Mood("전시·역사", {"전시": 0.5}, {"전시": 0.3, "역사": 0.2}),
}
# 이유는 명사로 끝나는 구다(화면이 뒤에 "이고/예요"를 붙인다). 없는 업종은 업종 글자, 없는 태그는 "태그 장소"로 말한다
CATEGORY_PHRASES = {"산책": "산책 장소", "전시": "전시 장소"}
TAG_PHRASES = {"walking_light": "걷기 편한 곳", "베이커리": "베이커리"}


def _picked(mood: Any) -> List[Mood]:
    """값 하나 또는 목록 → 아는 분위기들(표 순서). 모르는 값은 뺀다."""
    said = [mood] if isinstance(mood, str) else mood if isinstance(mood, list) else []
    return [found for name, found in MOODS.items() if name in said]


def _merged(mood: Any) -> Optional[Mood]:
    """여러 분위기를 하나로: 같은 업종·태그는 큰 가중치를 쓴다. 이름은 표 순서로 잇는다. 없으면 None."""
    picked = _picked(mood)
    if not picked:
        return None
    if len(picked) == 1:
        return picked[0]

    def top(maps: List[Dict[str, float]]) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for weights in maps:
            for key, weight in weights.items():
                out[key] = max(out.get(key, 0.0), weight)
        return out

    return Mood("·".join(m.label for m in picked), top([m.categories for m in picked]), top([m.tags for m in picked]))


def with_mood(prefs: TasteProfile, mood: Any) -> TasteProfile:
    """기존 취향에 분위기의 가중치를 더한 사본. 분위기가 없으면 그대로다."""
    found = _merged(mood)
    if found is None:
        return prefs

    def add(base: Dict[str, float], more: Dict[str, float]) -> Dict[str, float]:
        return {**base, **{key: base.get(key, 0.0) + weight for key, weight in more.items()}}

    return prefs.model_copy(update={"category_weights": add(prefs.category_weights, found.categories),
                                    "tag_weights": add(prefs.tag_weights, found.tags)})


def describe(reasons: List[str], mood: Any) -> List[str]:
    """엔진의 이유("category:카페", "tag:산책") 중 분위기가 더한 것을 사람이 읽을 말로 바꾼다. 그 밖은 그대로 둔다.
    업종과 같은 글자의 태그는 업종 말 하나만 남긴다(같은 이유를 두 번 말하지 않는다).
    분위기가 여럿이면 그 업종·태그를 가진 첫 분위기(표 순서)의 이름으로 말한다."""
    picked = _picked(mood)
    if not picked:
        return list(reasons)

    categories = {name for m in picked for name in m.categories}
    said = {r.partition(":")[2] for r in reasons if r.startswith("category:")} & categories

    def say(reason: str) -> str:
        kind, _, name = reason.partition(":")
        if kind == "category":
            owner = next((m for m in picked if name in m.categories), None)
            if owner is not None:
                return "{}에 어울리는 {}".format(owner.label, CATEGORY_PHRASES.get(name, name))
        if kind == "tag":
            owner = next((m for m in picked if name in m.tags), None)
            if owner is not None:
                return "{}에 어울리는 {}".format(owner.label, TAG_PHRASES.get(name, name + " 장소"))
        return reason

    kept = [r for r in reasons if not (r.startswith("tag:") and r[4:] in said)]
    return list(dict.fromkeys(say(r) for r in kept))
