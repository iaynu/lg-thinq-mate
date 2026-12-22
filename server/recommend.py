"""M4 추천·조건 판정(개발 C) 연결. 함수 모양은 stubs/m4.py와 같고 계산은 travel/engine이 한다.

core를 부르지 않는다(규칙 13). 저장하지 않으며 여행별 문맥은 travel/context.py에서 읽는다.
"""

import logging
from typing import Any, Dict, List, Optional, Sequence, Union

from pydantic import ValidationError

from app.errors import ApiError
from schemas import (
    Candidate,
    ConditionCheck,
    ConditionLedger,
    ErrorCode,
    ExtractedPlace,
    Itinerary,
    MemoryItem,
    TripConditionInput,
)
from travel import engine as e
from travel.bridge import Call, saved_places, to_candidate, to_check, to_engine_itinerary
from travel import region_first
from travel.context import contexts
from travel.taste import MOODS

log = logging.getLogger(__name__)


def recommend(
    snapshot: ConditionLedger, saved: List[ExtractedPlace], prefs: List[MemoryItem], *,
    include_place_ids: Sequence[str] = ()
) -> List[Candidate]:
    """목적지가 있으면 최대 5곳(주제 없음), 없으면 둘러보기 주제 4개 × 최대 4곳(theme). list_version은 M6가 매긴다.

    prefs(문장 기억)를 취향 점수로 바꾸는 규칙이 아직 없어 문맥의 취향에 조건의 분위기(mood)를 더해 쓴다.
    경로 조회에 실패한 후보는 travel_min이 None이다. 검색이 실패했고 낼 후보가 없으면 ApiError다."""
    call = Call(snapshot)
    if call.destination is None and call.snapshot.destination_place_id:  # 목적지가 없는 것처럼 추천하지 않는다
        raise ApiError(ErrorCode.NOT_FOUND, "목적지의 위치를 찾을 수 없습니다")
    # 지역 우선(places216 3단계, 지역 파일에 region_first가 있을 때만): 고른 지역의 찜만 넣고 목적지 목록은 그 지역을 앞으로
    region = region_first.chosen(call.destination, call.ctx.home)
    # 1.6.7: 같은 여행에서 검색으로 고른 곳(지역 파일 또는 검색 전용 보조 카탈로그에 있는 것만)을 찜처럼 맨 앞에 넣는다.
    # 지역으로 거르지 않는다. 보조 장소는 장소표에 없어 여기서 꺼낸다(추천 후보 풀에는 들어가지 않는다)
    extra = getattr(call.ctx.providers, "extra", None) or {}
    picked = [p for p in (call.places.get(i) or extra.get(i) for i in dict.fromkeys(include_place_ids)) if p is not None]
    chosen_saved = region_first.saved_in(saved_places(call, saved), region, call.ctx.position,
                                        call.engine.policy.discover_radius_m)
    pool_saved = picked + [p for p in chosen_saved if p.place_id not in {x.place_id for x in picked}]
    with call.errors():
        found, pool, warnings = call.engine.recommend_for(
            call.snapshot, call.ctx.position, call.ctx.home, pool_saved,
            call.prefs, destination=call.destination, area=region_first.area_for(call.area, call.destination),
            mood=call.mood)
    if call.destination is not None:  # 둘러보기(주제 묶음)는 묶음 순서를 지키려고 옮기지 않는다
        found = _keep_picked(call, found, pool, picked)
        found = region_first.region_first(found, region, [p.place_id for p in picked])
    if warnings:
        log.warning("추천 %s: 일부 후보가 빠졌습니다 %s", snapshot.trip_id, warnings)
    places = {item.place.place_id: item.place for item in pool}
    # 장소표에는 주입한 값을 덮어쓰지 않은 원래 정보를 넣는다(찜은 이미 장소표에 있다)
    contexts.add_places(snapshot.trip_id, [p for i, p in call.providers.found.items() if i in places]
                        + [p for p in picked if p.place_id not in call.places])  # 담은 보조 장소도 코스에 쓰게
    # 우회는 다음 지점이 목적지일 때만 목적지 도착이 늦어지는 분이다. 코스 초안을 만든 뒤에는 단정할 수 없다.
    detour_known = call.destination is not None and not call.ctx.course_drafted
    return [to_candidate(c, places[c.place_id], detour_known, call.mood, region) for c in found]


def _keep_picked(call: Call, found: List[e.Candidate], pool: List[e.CandidateInput],
                 picked: List[e.PlaceInfo]) -> List[e.Candidate]:
    """검색으로 고른 곳이 목록 상한(policy.max_candidates)에서 밀려났으면(먼 곳이라 귀가 조건을 어기는 등) 되살린다.
    고른 곳은 같은 엔진 규칙으로 후보를 만들고, 그만큼 원래 목록의 뒤쪽을 뺀다(고른 곳이 없으면 그대로)."""
    shown = {c.place_id for c in found}
    lost = [p.place_id for p in picked if p.place_id not in shown]
    if not lost:
        return found
    policy = call.engine.policy
    revived = e.recommend(call.snapshot, [c for c in pool if c.place.place_id in lost], call.prefs, policy=policy)
    room = max(policy.max_candidates - len(revived), 0)
    return revived + found[:room]


def check(
    target: Union[Candidate, Itinerary], snapshot: ConditionLedger
) -> List[ConditionCheck]:
    """지금 위치·시각에서 후보 하나 또는 코스를 다시 판정한다."""
    call = Call(snapshot)
    with call.errors():
        if isinstance(target, Itinerary):
            course = to_engine_itinerary(target, call.ctx.visited_ids)
            call.find([x.place_id for x in course.stops])
            timed = call.engine.retime(course, call.places, call.position, call.ctx.home, call.snapshot)
            if timed is None:
                raise call.provider_error("코스의 구간 조회 실패")
            return [to_check(c, call.places) for c in timed.checks]
        [item] = call.engine.inputs(call.snapshot, call.ctx.position, call.ctx.home,
                                    [(call.find([target.place_id])[0], "saved_exact")], dest=call.destination)
    return [to_check(c) for c in e.check(item.target, call.snapshot)]


def check_conditions(sets: Sequence[TripConditionInput], origin: Optional[str]) -> None:
    """저장하기 전 조건 값 검사(core가 부르는 선택 함수). 틀리면 VALIDATION_ERROR이고 원장은 바뀌지 않는다.
    mood는 닫힌 목록(travel/taste.MOODS)의 값 하나 또는 그 값들의 목록(1.5.3, 1개 이상)만 받는다.
    값 없이 "상관없음"(stated_unlimited)은 된다."""
    for c in sets:
        if c.key != "mood" or (c.value is None and c.stated_unlimited):
            continue
        values = c.value if isinstance(c.value, list) and c.value else [c.value]
        if not all(isinstance(v, str) and v in MOODS for v in values):
            raise ApiError(ErrorCode.VALIDATION_ERROR,
                           "mood는 {} 중 하나 또는 그 목록이어야 합니다".format(", ".join(MOODS)), origin)


def similar(place: ExtractedPlace, keep_attrs: List[str], snapshot: ConditionLedger) -> List[Candidate]:
    # snapshot은 지금 조건 원장이다. 계산은 아직 없다. 조건을 검사하지 않은 후보를 내지 않는다.
    raise ApiError(ErrorCode.INVALID_STATE, "비슷한 곳 찾기는 아직 연결되지 않았습니다")


def should_suggest(state: Dict[str, Any]) -> bool:
    """state는 엔진 SuggestState 모양이다."""
    try:
        return e.should_suggest(e.SuggestState.model_validate(state)).suggest
    except ValidationError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "선제 제안 상태의 모양이 다릅니다") from exc
