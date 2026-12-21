"""카카오모빌리티 길찾기로 실제 도로 좌표선을 녹화해 fixture를 만든다. 한 번 녹화하면 이후 테스트·시연은 키 없이 돈다.

  python -m travel.record_roads                         yangpyeong.json → yangpyeong_road.json
  python -m travel.record_roads --depart 2026-12-19T10:00:00+09:00

- 모든 지점 쌍(집 + 장소, 방향별)에 대해 길찾기를 한 번씩 부른다. 장소가 6곳이면 42회다.
- 출발 시각을 주면 미래 출발 길찾기(그 시각의 예상 교통)로 받는다. 모든 구간에 같은 시각을 쓴다(한계).
- 원본 장소 좌표 근처에 도로가 없어 길찾기가 실패하면 가장 가까운 실제 주차장 좌표로 옮긴다.
  실제 장소의 이름·정보는 저장하지 않는다. 장소 이름과 영업시간·주차 같은 속성은 원본(팀 제작 더미) 그대로다.
- 키는 KAKAO_REST_API_KEY(환경변수 또는 .env)에서만 읽고 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from itertools import permutations

from .engine import road
from .engine.conditions import haversine_m
from .engine.road import RoadPath
from .engine.schemas import GeoPoint
from .providers.fixture import FIXTURE_DIR
from .providers.interface import ProviderError
from .providers.kakao import KakaoRoutes

CATEGORY = "https://dapi.kakao.com/v2/local/search/category.json"


def thin(path: RoadPath, seconds: float, min_gap_m: float = 25.0) -> RoadPath:
    """점이 너무 촘촘하면 줄인다. 합친 구간의 속도는 그 구간을 지나는 시간이 같도록 다시 계산한다."""
    pts, speeds = [path.points[0]], []
    span_len = span_time = 0.0
    for i, (a, b) in enumerate(zip(path.points, path.points[1:])):
        seg = haversine_m(a, b)
        span_len += seg
        span_time += seg / (path.speeds_kmh[i] / 3.6)
        last = i == len(path.points) - 2
        speed_changes = not last and abs(path.speeds_kmh[i + 1] - path.speeds_kmh[i]) > 0.5
        if span_len >= min_gap_m or speed_changes or last:
            chord = haversine_m(pts[-1], b)
            pts.append(b)
            speeds.append(max(chord, 0.1) / span_time * 3.6 if span_time else path.speeds_kmh[i])
            span_len = span_time = 0.0
    thinned = RoadPath(points=pts, speeds_kmh=speeds, source=path.source)
    k = road.travel_seconds(thinned) / seconds
    return thinned.model_copy(update={"speeds_kmh": [round(s * k, 2) for s in speeds]})


def nearest_parking(api: KakaoRoutes, p: GeoPoint, radius_m: int = 5000) -> GeoPoint | None:
    body = api._get(CATEGORY, {"category_group_code": "PK6", "x": p.lng, "y": p.lat, "radius": radius_m,
                               "sort": "distance", "size": 1})
    docs = body.get("documents") or []
    return GeoPoint(lat=round(float(docs[0]["y"]), 6), lng=round(float(docs[0]["x"]), 6)) if docs else None


def record(src: str, out: str, depart: datetime | None, say=print) -> dict:
    api = KakaoRoutes.from_env()
    if api is None:
        raise SystemExit("KAKAO_REST_API_KEY가 없습니다(.env 확인)")
    data = json.loads((FIXTURE_DIR / src).read_text(encoding="utf-8"))
    home = GeoPoint(**data["points"]["home"])
    places = {p["place_id"]: p for p in data["places"]}
    locs = {"home": home}

    moved = {}
    for pid, place in places.items():
        here = GeoPoint(**place["location"])
        try:
            api.directions(home, here, depart)
            locs[pid] = here
        except ProviderError as exc:
            if exc.kind != "not_supported":
                raise
            spot = nearest_parking(api, here)
            if spot is None:
                say(f"  {pid}: 근처에 도로·주차장이 없어 제외")
                continue
            locs[pid] = spot
            moved[pid] = round(haversine_m(here, spot))
            say(f"  {pid}: 도로가 없어 가장 가까운 주차장 좌표로 이동({moved[pid]}m)")

    roads, legs, failed = {}, {}, []
    for a, b in permutations(locs, 2):
        try:
            path, seconds, meters = api.directions(locs[a], locs[b], depart)
        except ProviderError as exc:
            failed.append(f"{a}>{b}:{exc.kind}")
            continue
        path = thin(path, seconds)
        roads[f"{a}>{b}"] = {"points": [[p.lat, p.lng] for p in path.points], "speeds_kmh": path.speeds_kmh}
        legs[f"{a}>{b}"] = {"s": seconds, "m": meters}
    say(f"  구간 {len(legs)}개 녹화, 실패 {len(failed)}개 {failed if failed else ''}, 호출 {api.calls}회")

    for p in data["places"]:
        if p["place_id"] in locs:
            p["location"] = locs[p["place_id"]].model_dump()
    for pre in data.get("preloaded", []):
        pid = pre["place"]["place_id"]
        if pid in locs:
            pre["place"]["location"] = locs[pid].model_dump()
    data["legs"], data["roads"] = legs, roads
    data["recorded_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    data["road_meta"] = {
        "source": "kakao_mobility_directions",
        "depart_at": depart.isoformat() if depart else None,
        "moved_to_parking_m": moved,
        "note": "도로 좌표선·소요 시간은 실제 길찾기 응답. 장소 이름·영업시간·주차 등 속성은 팀 제작 더미이고, "
                "도로가 없던 장소는 가장 가까운 주차장 좌표로 옮겼다(실제 장소 정보는 저장하지 않음).",
    }
    (FIXTURE_DIR / out).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    say(f"  저장: travel/fixtures/{out}")
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--src", default="yangpyeong.json")
    parser.add_argument("--out", default="yangpyeong_road.json")
    parser.add_argument("--depart", default="2026-12-19T10:00:00+09:00", help="미래 출발 시각. 'now'면 현재 교통")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    depart = None if args.depart == "now" else datetime.fromisoformat(args.depart)
    record(args.src, args.out, depart)
    return 0


if __name__ == "__main__":
    sys.exit(main())
