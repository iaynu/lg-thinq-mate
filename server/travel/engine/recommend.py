"""M4 추천·유사 대안·선제 제안 판단. 모두 상태 없는 순수 함수.

후보는 호출자가 넘긴 실제 검색·찜 결과에서만 만든다. 모자라면 있는 수만 돌려준다(R-16).
"""
from __future__ import annotations

from dataclasses import replace
from collections.abc import Iterable
from datetime import timedelta

from .conditions import check
from .policy import DEFAULT_POLICY, TravelPolicy
from .schemas import (Candidate, CandidateInput, CheckTarget, EngineSnapshot, PlaceInfo, SuggestDecision,
                      SuggestState, TasteProfile, TasteScore)

SAVED_ORIGINS = ("saved_exact", "preloaded")   # 찜에서 온 장소. 사전 적재도 찜이며 출처만 따로 표시한다(C-11)
ORIGIN_PRIORITY = {"saved_exact": 0, "preloaded": 1, "similar_to": 2, "destination_search": 3, "route_corridor": 4,
                   "preference": 5, "discover": 6}


def taste_score(place: PlaceInfo, prefs: TasteProfile) -> TasteScore:
    """취향 점수는 조건 판정과 분리한다. 0~1로 자른다."""
    score, reasons = 0.0, []
    weight = prefs.category_weights.get(place.category or "", 0.0)
    if weight:
        score += weight
        reasons.append(f"category:{place.category}")
    for tag in place.tags:
        if tag in prefs.tag_weights:
            score += prefs.tag_weights[tag]
            reasons.append(f"tag:{tag}")
        if tag in prefs.avoid_tags:
            score -= 0.5
            reasons.append(f"avoid:{tag}")
    return TasteScore(score=round(min(max(score, 0.0), 1.0), 3), reasons=reasons)


def _ranked(snapshot: EngineSnapshot, pool: list[CandidateInput], prefs: TasteProfile, policy: TravelPolicy) -> list:
    """같은 장소는 출처 우선순위가 높은 쪽 하나만 남기고, 조건 위반 없음 → 찜 → 취향 → 이동시간 → ID 순으로 줄 세운다."""
    best: dict[str, CandidateInput] = {}
    for item in pool:
        seen = best.get(item.place.place_id)
        if seen is None or ORIGIN_PRIORITY[item.origin] < ORIGIN_PRIORITY[seen.origin]:
            best[item.place.place_id] = item
    rows = []
    for item in best.values():
        checks = check(item.target or CheckTarget(place=item.place), snapshot, policy)
        taste = taste_score(item.place, prefs)
        violated = any(c.state == "violated" for c in checks)
        key = (violated, item.origin not in SAVED_ORIGINS, -taste.score,
               item.drive_s is None, item.drive_s or 0, item.place.place_id)
        rows.append((key, item, checks, taste))
    rows.sort(key=lambda r: r[0])
    return [(item, checks, taste) for _, item, checks, taste in rows]


def _candidate(rank: int, list_version: int, item: CandidateInput, checks, taste: TasteScore,
               theme: str | None = None) -> Candidate:
    return Candidate(id=f"{list_version}:{item.place.place_id}", list_version=list_version,
                     place_id=item.place.place_id, rank=rank, origin=item.origin, similar_to=item.similar_to,
                     checks=checks, taste=taste, drive_s=item.drive_s, detour_s=item.detour_s,
                     same_attrs=item.same_attrs, diff_attrs=item.diff_attrs, theme=theme)


def recommend(snapshot: EngineSnapshot, pool: list[CandidateInput], prefs: TasteProfile,
              list_version: int = 1, policy: TravelPolicy = DEFAULT_POLICY) -> list[Candidate]:
    """[7장] 조건 위반 없는 찜 장소 → 취향 점수 → 이동시간 순으로 최대 policy.max_candidates개(묶음 없음).

    pool은 찜·사전 적재·목적지 주변 검색 결과를 합친 것이다. 같은 장소는 출처 우선순위가 높은 쪽 하나만 남긴다.
    """
    rows = _ranked(snapshot, pool, prefs, policy)[: policy.max_candidates]
    return [_candidate(rank, list_version, *row) for rank, row in enumerate(rows, start=1)]


def theme_fits(place: PlaceInfo, policy: TravelPolicy = DEFAULT_POLICY) -> list[tuple[int, int]]:
    """이 장소가 들어갈 수 있는 묶음의 (번호, 맞는 정도). 잘 맞는 순, 같으면 앞 묶음. 맞는 묶음이 없으면 빈 목록."""
    indoor = place.indoor.value if isinstance(place.indoor.value, bool) else None
    fits = [(i, t.fit(place.category, place.tags, indoor)) for i, t in enumerate(policy.themes)]
    return sorted([f for f in fits if f[1] > 0], key=lambda f: (-f[1], f[0]))


def recommend_themed(snapshot: EngineSnapshot, pool: list[CandidateInput], prefs: TasteProfile,
                     list_version: int = 1, policy: TravelPolicy = DEFAULT_POLICY,
                     mood: str | Iterable[str] | None = None) -> list[Candidate]:
    """둘러보기(목적지 없음) 추천. 묶음마다 최대 policy.theme_size곳, 목록 전체에서 한 장소는 한 번만 나온다.

    묶음 안의 순서: 조건 위반 없음 → 찜 → 그 묶음에 맞는 정도(theme_fits) → 취향 → 이동시간 → ID.
    1단계: 묶음마다, 가장 잘 맞는 묶음이 그 묶음인 장소를 위 순서로 policy.theme_size곳까지 넣는다.
    2단계: 덜 찬 묶음은 묶음 순서대로, 아직 안 쓴 장소 중 그 묶음에도 맞는 곳을 위 순서로 채운다.
    결과는 묶음 순서(policy.themes_for(mood)) → 묶음 안 순서이고 rank는 목록 전체에서 1부터 이어진다. 빈 묶음은 결과에 없다.
    어느 묶음에도 맞지 않는 장소(예: 레포츠·마트)는 내지 않는다.
    """
    policy = replace(policy, themes=policy.themes_for(mood))   # 분위기별 맨 앞 묶음. 같은 점수면 앞 묶음이 가진다
    rows = _ranked(snapshot, pool, prefs, policy)
    fits = [dict(theme_fits(item.place, policy)) for item, _, _ in rows]

    def order(i: int, r: int) -> tuple:
        item, checks, _ = rows[r]
        violated = any(c.state == "violated" for c in checks)
        return (violated, item.origin not in SAVED_ORIGINS, -fits[r][i], r)

    best = {r: min(fit, key=lambda i: (-fit[i], i)) for r, fit in enumerate(fits) if fit}
    bins = [sorted((r for r, b in best.items() if b == i), key=lambda r, i=i: order(i, r))[: policy.theme_size]
            for i in range(len(policy.themes))]
    used = {r for members in bins for r in members}
    for i, members in enumerate(bins):
        spare = sorted((r for r, fit in enumerate(fits) if r not in used and i in fit), key=lambda r: order(i, r))
        members += spare[: policy.theme_size - len(members)]
        used.update(members)
        members.sort(key=lambda r: order(i, r))
    out: list[Candidate] = []
    for i, members in enumerate(bins):
        for r in members:
            out.append(_candidate(len(out) + 1, list_version, *rows[r], theme=policy.themes[i].title))
    return out


def similar(place: PlaceInfo, keep_attrs: list[str], pool: list[CandidateInput]) -> list[CandidateInput]:
    """유지할 속성 태그를 모두 가진 다른 장소와 같은 점·다른 점. pool은 M7 실제 검색 결과다."""
    if not keep_attrs:
        return []
    mine = set(place.tags)
    out = [c.model_copy(update={"origin": "similar_to", "similar_to": place.place_id,
                                "same_attrs": sorted(mine & set(c.place.tags)),
                                "diff_attrs": sorted(mine ^ set(c.place.tags))})
           for c in pool if c.place.place_id != place.place_id and set(keep_attrs) <= set(c.place.tags)]
    return sorted(out, key=lambda c: (c.drive_s is None, c.drive_s or 0, c.place.place_id))


def should_suggest(state: SuggestState, policy: TravelPolicy = DEFAULT_POLICY) -> SuggestDecision:
    """[5장 5번] 선제 제안 억제 규칙. 조건을 위반하는 장소와 분기가 임박한 제안은 하지 않는다."""
    if state.recommendations_stopped:
        return SuggestDecision(suggest=False, reason="stopped_by_user")
    if state.pending_approval:
        return SuggestDecision(suggest=False, reason="approval_pending")
    if state.event_id in state.seen_event_ids:
        return SuggestDecision(suggest=False, reason="event_already_suggested")
    if state.place_id in state.declined_place_ids:
        return SuggestDecision(suggest=False, reason="place_declined")
    if state.last_suggested_at and state.now - state.last_suggested_at < timedelta(minutes=policy.suggest_min_interval_min):
        return SuggestDecision(suggest=False, reason="min_interval")
    if state.has_violation:
        return SuggestDecision(suggest=False, reason="condition_violated")
    if state.seconds_to_branch is not None and state.seconds_to_branch < policy.suggest_min_lead_s:
        return SuggestDecision(suggest=False, reason="too_late_to_branch")
    return SuggestDecision(suggest=True, reason="ok")
