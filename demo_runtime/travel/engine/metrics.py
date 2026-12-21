"""지표 집계 순수 함수(13-6 보완 1). M6는 이벤트를 기록만 하고 숫자는 여기서 만든다."""
from __future__ import annotations

from typing import Iterable

from .schemas import ConditionCheck, ConditionMetrics, PlaceInfo


def _rate(top: int, bottom: int) -> float | None:
    return round(top / bottom, 4) if bottom else None


def condition_metrics(checks: Iterable[ConditionCheck], _nested: bool = True) -> ConditionMetrics:
    """C-5 두 기준. '해당 없음'은 두 분모에서 모두 뺀다. 여유 부족은 충족으로 센다."""
    checks = list(checks)
    count = {state: sum(c.state == state for c in checks) for state in ("met", "violated", "unknown", "not_applicable")}
    judged = count["met"] + count["violated"]
    out = ConditionMetrics(
        total=len(checks), margin_short=sum("margin_short" in c.flags for c in checks),
        rate_all=_rate(count["met"], judged + count["unknown"]), rate_decidable=_rate(count["met"], judged),
        unknown_rate=_rate(count["unknown"], judged + count["unknown"]), **count)
    if _nested:
        for key in sorted({c.key for c in checks}):
            out.by_key[key] = condition_metrics([c for c in checks if c.key == key], _nested=False)
    return out


def fallback_rate(places: Iterable[PlaceInfo]) -> float | None:
    """C-11 대체율: 영상에서 온 장소 중 사전 적재로 대체된 비율."""
    kinds = [p.source_kind for p in places if p.source_kind in ("video_analysis", "preloaded")]
    return _rate(kinds.count("preloaded"), len(kinds))


def acceptance_by_origin(events: Iterable[tuple[str, bool]]) -> dict[str, dict]:
    """C-12 추천 근거별 수락률. events는 (origin, 수락 여부)."""
    out: dict[str, dict] = {}
    for origin, accepted in events:
        row = out.setdefault(origin, {"shown": 0, "accepted": 0, "rate": None})
        row["shown"] += 1
        row["accepted"] += bool(accepted)
    for row in out.values():
        row["rate"] = _rate(row["accepted"], row["shown"])
    return dict(sorted(out.items()))
