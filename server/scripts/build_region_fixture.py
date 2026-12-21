"""한국관광공사 TourAPI 전국 장소 자료(national_places.json)에서 지역 파일(travel/fixtures/<이름>.json)을 만든다.

사용 예(경주):
  python -I server/scripts/build_region_fixture.py --input <자료 경로> --region 47 130 \
      --prefix "경상북도 경주시" --prefix "경북 경주시" --bbox 35.6,36.1,128.9,129.6 \
      --home-contentid 128202 --dest-name 경주 --dest-key gyeongju \
      --scenario 126207 --scenario 2658227 --scenario 1492402 --scenario 126214 \
      --saved 2658227 --saved 126207 --quota 12=30,14=10,28=8,38=8,39=24 --out gyeongju.json

다른 지역은 --region 코드, --prefix, --bbox, --home, --dest-*, --scenario, --quota만 바꾼다.

입력은 저장소 밖의 신뢰할 수 없는 자료다. 이 스크립트는 읽기만 하고 원본을 복사하지 않으며, 저장소 안의 파일을 입력으로 받지 않는다.
시각·영업시간·주차·혼잡은 자료에 없으므로 지어내지 않고 빈 칸으로 둔다(로더에서 "확인 불가").
이동 시간은 실측이 아니다: 직선거리 × 도로계수 ÷ 평균속도로 낸 추정값이고 파일에 legs_source: "estimate"로 표시한다.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "server" / "travel" / "fixtures"

# 장소 유형(TourAPI contenttypeid). 숙박 32, 여행코스 25, 축제 15는 주인 결정으로 제외한다.
TYPE_NAMES = {"12": "관광지", "14": "문화시설", "28": "레포츠", "38": "쇼핑", "39": "음식점"}
DEFAULT_QUOTA = {"12": 30, "14": 10, "28": 8, "38": 8, "39": 24}   # 합 80
# 공공누리 표시(자료의 cpyrhtDivCd). 요건 설명은 docs/iaynu/region-fixture.md 참고.
COPYRIGHT_LABEL = {"Type1": "공공누리 제1유형", "Type3": "공공누리 제3유형"}
# 엔진 체류 기본값이 있는 업종(policy.py). 이 밖의 업종은 추천에만 나오고 코스에는 들지 않는다.
# 관광지·문화시설·레포츠·쇼핑은 주인 결정(2026-12-16)으로 임시 체류 기본값이 추가돼 코스에 든다.
MART_NAMES = ("이마트", "홈플러스", "롯데마트", "코스트코", "농협하나로마트", "메가마트", "홈플러스 메가푸드마켓")
DWELL_CATEGORIES = {"카페", "빵집", "전시", "산책", "공원", "해변", "식당", "마트", "시장",
                    "관광지", "문화시설", "레포츠", "쇼핑"}

ROAD_FACTOR = 1.3          # 직선거리 → 도로 거리 계수(추정)
AVG_SPEED_KMH = 40.0       # 평균 주행 속도(추정, 시내·국도 혼합)


def haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    """(lat, lng) 두 점의 거리(미터)."""
    lat1, lng1, lat2, lng2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


def parse_point(text: str) -> tuple[float, float]:
    lat, lng = (float(x) for x in text.split(","))
    return lat, lng


def coords(item: dict) -> tuple[float, float] | None:
    """mapy(위도)·mapx(경도). 없거나 0이면 None."""
    try:
        lat, lng = float(item.get("mapy") or 0), float(item.get("mapx") or 0)
    except (TypeError, ValueError):
        return None
    if not lat or not lng:
        return None
    return lat, lng


def in_region(item: dict, regn: str, signgu: str, prefixes: list[str]) -> tuple[bool, bool, bool]:
    """지역 코드(lDongRegnCd·lDongSignguCd) 또는 주소 앞부분으로 거른다. (포함 여부, 코드 일치, 주소 일치)."""
    code_ok = item.get("lDongRegnCd") == regn and item.get("lDongSignguCd") == signgu
    addr = item.get("addr1") or ""
    addr_ok = any(addr.startswith(p) for p in prefixes)
    return code_ok or addr_ok, code_ok, addr_ok


def map_category(item: dict) -> str:
    """유형과 세부 분류(lclsSystm3)를 엔진 업종 이름으로 바꾼다. 맞는 업종이 없으면 유형 이름을 쓴다(관광지·문화시설·레포츠·쇼핑도 체류 기본값이 있어 코스에 든다)."""
    t = str(item.get("contenttypeid") or "")
    code = item.get("lclsSystm3") or ""
    name = item.get("title") or ""
    if t == "39":
        if code.startswith("FD05"):
            return "카페"
        if code == "FD030100":
            return "빵집"
        return "식당"
    if t == "14":
        return "전시" if code.startswith("VE07") else "문화시설"
    if t == "38":
        if code.startswith("SH06"):
            return "시장"
        if name.startswith(MART_NAMES):   # 대형 식료품 마트만. ABC마트·하이마트 같은 상호 글자는 마트가 아니다
            return "마트"
        return "쇼핑"
    if t == "12":
        if code.startswith("NA0209"):
            return "해변"
        if code.startswith(("VE03", "NA0401", "NA0407")):
            return "공원"
        if code.startswith(("VE0401", "VE0403", "NA0501")):
            return "산책"
        return "관광지"
    return TYPE_NAMES.get(t, "기타")


def place_record(item: dict, category: str) -> dict:
    lat, lng = coords(item)
    cp = item.get("cpyrhtDivCd") or ""
    return {
        "place_id": "tour-" + str(item["contentid"]),
        "name": item["title"],
        "category": category,
        "location": {"lat": lat, "lng": lng},
        "tags": [],
        "source_kind": "search",   # 로더가 허용하는 값은 video_analysis·preloaded·search뿐이다. 출처는 provenance에 쓴다
        "provenance": {
            "provider": "한국관광공사 TourAPI",
            "contentid": str(item["contentid"]),
            "contenttypeid": str(item["contenttypeid"]),
            "lclsSystm3": item.get("lclsSystm3") or None,
            "copyright_type": cp or None,
            "copyright_label": COPYRIGHT_LABEL.get(cp),
        },
    }


def select(cands: list[dict], quota: dict[str, int], forced: list[str]) -> tuple[list[dict], dict]:
    """cands: {item, category, dist_m}. 시나리오 장소를 먼저 넣고, 나머지는 유형별 할당을 업종 순환으로 고른다.
    업종 순환에서 각 업종은 기준점에서 가까운 순서로 한 장씩 번갈아 들어가므로 한 업종만 몰리지 않고 주요 관광권이 가운데 온다."""
    by_id = {str(c["item"]["contentid"]): c for c in cands}
    chosen, notes = [], {}
    for cid in forced:
        if cid not in by_id:
            raise SystemExit("시나리오 장소 {} 를 찾을 수 없습니다(지역·유형·좌표를 확인).".format(cid))
        chosen.append(by_id[cid])
    taken = {str(c["item"]["contentid"]) for c in chosen}
    for t in sorted(quota, key=lambda x: list(TYPE_NAMES).index(x) if x in TYPE_NAMES else 99):
        need = quota[t] - sum(1 for c in chosen if str(c["item"]["contenttypeid"]) == t)
        pools: dict[str, list[dict]] = {}
        for c in sorted(cands, key=lambda c: (c["dist_m"], str(c["item"]["contentid"]))):
            if str(c["item"]["contenttypeid"]) == t and str(c["item"]["contentid"]) not in taken:
                pools.setdefault(c["category"], []).append(c)
        order = sorted(pools, key=lambda k: (pools[k][0]["dist_m"], k))
        picked = []
        while need > 0 and any(pools.values()):
            for k in order:
                if need <= 0:
                    break
                if pools[k]:
                    picked.append(pools[k].pop(0))
                    need -= 1
        chosen.extend(picked)
        notes[t] = {"requested": quota[t], "short": need > 0}
    chosen.sort(key=lambda c: (list(TYPE_NAMES).index(str(c["item"]["contenttypeid"])), c["dist_m"],
                               str(c["item"]["contentid"])))
    return chosen, notes


def build(data: dict, args: argparse.Namespace) -> tuple[dict, dict]:
    items = data["items"] if isinstance(data, dict) else data
    bbox = tuple(float(x) for x in args.bbox.split(",")) if args.bbox else None
    prefixes = args.prefix or []
    stats = {"total": len(items), "region": 0, "by_code_only": 0, "by_addr_only": 0, "excluded_type": {},
             "no_location": [], "outside_bbox": [], "no_name": 0}
    region_items = []
    for it in items:
        if not isinstance(it, dict) or "contentid" not in it:
            continue
        ok, code_ok, addr_ok = in_region(it, args.region[0], args.region[1], prefixes)
        if not ok:
            continue
        stats["region"] += 1
        if code_ok and not addr_ok:
            stats["by_code_only"] += 1
        elif addr_ok and not code_ok:
            stats["by_addr_only"] += 1
        t = str(it.get("contenttypeid") or "")
        if t not in TYPE_NAMES:
            stats["excluded_type"][t] = stats["excluded_type"].get(t, 0) + 1
            continue
        region_items.append(it)

    home_item = None
    if args.home_contentid:
        home_item = next((i for i in items if str(i.get("contentid")) == args.home_contentid), None)
        if home_item is None or coords(home_item) is None:
            raise SystemExit("출발지 장소 {} 를 찾을 수 없거나 좌표가 없습니다.".format(args.home_contentid))
        home_pt = coords(home_item)
    else:
        home_pt = parse_point(args.home)

    cands = []
    for it in region_items:
        if not (it.get("title") or "").strip():
            stats["no_name"] += 1
            continue
        pt = coords(it)
        if pt is None:
            stats["no_location"].append(str(it["contentid"]))
            continue
        if bbox and not (bbox[0] <= pt[0] <= bbox[1] and bbox[2] <= pt[1] <= bbox[3]):
            stats["outside_bbox"].append(str(it["contentid"]))   # 보조 확인: 지역 코드와 좌표가 어긋난 자료
            continue
        cands.append({"item": it, "category": map_category(it), "pt": pt})

    forced = list(args.scenario or [])
    forced_pts = [c["pt"] for c in cands if str(c["item"]["contentid"]) in forced]
    if not forced_pts:
        raise SystemExit("시나리오 장소가 하나도 지역 안에 없습니다. --scenario를 확인하세요.")
    center = (sum(p[0] for p in forced_pts) / len(forced_pts), sum(p[1] for p in forced_pts) / len(forced_pts))
    for c in cands:
        c["dist_m"] = haversine_m(center, c["pt"])

    quota = {}
    spec = args.quota.split(",") if args.quota else ["%s=%d" % (k, v) for k, v in DEFAULT_QUOTA.items()]
    for part in spec:
        k, _, v = part.partition("=")
        quota[k.strip()] = int(v)
    chosen, notes = select(cands, quota, forced)

    places = [place_record(c["item"], c["category"]) for c in chosen]
    ids = {p["place_id"] for p in places}
    saved = ["tour-" + s for s in (args.saved or [])]
    if any(s not in ids for s in saved):
        raise SystemExit("--saved 장소가 선택 목록에 없습니다: {}".format(saved))

    dest_key = args.dest_key
    points = {"home": {"lat": home_pt[0], "lng": home_pt[1]}, dest_key: {"lat": center[0], "lng": center[1]}}
    nodes = ["home", dest_key] + [p["place_id"] for p in places]
    locs = {"home": home_pt, dest_key: center}
    locs.update({p["place_id"]: (p["location"]["lat"], p["location"]["lng"]) for p in places})
    legs = {}
    for a in nodes:
        for b in nodes:
            if a == b:
                continue
            m = round(haversine_m(locs[a], locs[b]) * ROAD_FACTOR)
            s = round(m / (AVG_SPEED_KMH / 3.6))
            legs[a + ">" + b] = {"s": s, "m": m}

    fixture = {
        "note": "TourAPI 전국 장소 자료에서 만든 시연 지역 파일. 장소 이름·좌표·유형은 자료 그대로다. "
                "영업시간·주차·혼잡·실내 여부는 자료에 없어 비웠고(확인 불가), 이동 시간·거리는 추정값이다(legs_source). "
                "출발지와 목적지 점은 자료의 장소 좌표를 따른 대체값이다. 실측 경로(카카오)로 교체 예정.",
        "recorded_at": args.recorded_at,
        "day": args.day,
        "home": "home",
        "destinations": {args.dest_name: dest_key},
        "saved": saved,
        "points": points,
        "places": places,
        "legs": "__LEGS__",
        "legs_source": "estimate",
        "legs_note": "직선거리 × %.1f ÷ 평균 %.0fkm/h 추정. 실측으로 교체 예정" % (ROAD_FACTOR, AVG_SPEED_KMH),
        "weather": [],
        "preloaded": [],
        "source": args.source,
    }
    text = json.dumps(fixture, ensure_ascii=False, indent=1)
    legs_text = "{\n" + ",\n".join(
        "  " + json.dumps(k, ensure_ascii=False) + ": " + json.dumps(v, separators=(",", ":"))
        for k, v in legs.items()) + "\n }"
    text = text.replace('"__LEGS__"', legs_text)

    by_type, by_cat = {}, {}
    for c in chosen:   # places와 같은 순서
        t = str(c["item"]["contenttypeid"])
        by_type[t] = by_type.get(t, 0) + 1
        by_cat[c["category"]] = by_cat.get(c["category"], 0) + 1
    report = {
        "stats": stats,
        "candidates_by_type": {t: sum(1 for c in cands if str(c["item"]["contenttypeid"]) == t) for t in TYPE_NAMES},
        "selected_by_type": by_type,
        "selected_by_category": by_cat,
        "quota": notes,
        "places": len(places),
        "legs": len(legs),
        "center": center,
        "ambiguous": sorted({(str(c["item"].get("lclsSystm3") or ""), c["item"]["contenttypeid"], c["category"])
                             for c in chosen if c["category"] not in DWELL_CATEGORIES}),
    }
    return {"_text": text}, report


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--input", required=True, help="national_places.json 경로(저장소 밖)")
    p.add_argument("--region", nargs=2, required=True, metavar=("REGN", "SIGNGU"), help="lDongRegnCd lDongSignguCd")
    p.add_argument("--prefix", action="append", help="addr1 앞부분(여러 번 가능)")
    p.add_argument("--bbox", help="보조 좌표 상자 min_lat,max_lat,min_lng,max_lng")
    p.add_argument("--home", help="출발지 lat,lng (--home-contentid가 없을 때)")
    p.add_argument("--home-contentid", help="출발지로 쓸 자료 장소 contentid")
    p.add_argument("--dest-name", required=True, help="목적지 이름(화면에 말하는 이름)")
    p.add_argument("--dest-key", required=True, help="points의 목적지 키")
    p.add_argument("--scenario", action="append", help="반드시 넣을 contentid(여러 번 가능)")
    p.add_argument("--saved", action="append", help="찜할 contentid(여러 번 가능)")
    p.add_argument("--quota", help="유형별 개수. 예: 12=30,14=10,28=8,38=8,39=24")
    p.add_argument("--day", default="2026-12-19")
    p.add_argument("--recorded-at", default=None, help="자료 기록 시각. 비우면 자료의 downloaded_at")
    p.add_argument("--source", default="한국관광공사 TourAPI(national_places.json)")
    p.add_argument("--out", required=True, help="fixtures 안의 파일 이름(예: gyeongju.json)")
    p.add_argument("--fixtures-dir", default=str(FIXTURES_DIR), help="테스트용 출력 폴더")
    p.add_argument("--report", help="매핑·선택 결과를 적을 JSON 경로(저장소 밖 권장)")
    args = p.parse_args(argv)

    src = Path(args.input).resolve()
    if REPO_ROOT in src.parents:
        raise SystemExit("저장소 안의 파일은 입력으로 쓰지 않습니다(원본 커밋 방지).")
    if not args.out.endswith(".json") or "/" in args.out or "\\" in args.out or args.out.startswith("."):
        raise SystemExit("--out은 파일 이름만 받습니다(.json).")
    out = Path(args.fixtures_dir).resolve() / args.out
    data = json.loads(src.read_text(encoding="utf-8"))
    if args.recorded_at is None:
        args.recorded_at = data.get("downloaded_at", "2026-01-01T00:00:00+09:00")
    if not args.home and not args.home_contentid:
        raise SystemExit("--home 또는 --home-contentid가 필요합니다.")
    if not args.source:
        raise SystemExit("--source가 필요합니다.")
    fixture, report = build(data, args)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as f:  # 3.9 write_text에는 newline이 없다
        f.write(fixture["_text"] + "\n")
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("wrote", out, "places", report["places"], "legs", report["legs"])
    print("by type", report["selected_by_type"])
    print("by category", report["selected_by_category"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
