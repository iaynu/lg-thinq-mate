"""S4 데이터 확보율 측정: 데모 지역 후보 표본의 영업시간·주차·쉬는날·실내 정보를 얼마나 얻는지 센다.

  python -m travel.measure_coverage                    후보 30곳(실제 카카오 로컬 + TourAPI)
  python -m travel.measure_coverage --count 100        표본 크기 변경(업종 4개를 번갈아 담음)
  python -m travel.measure_coverage --replay DIR       저장한 원응답(DIR/raw)으로 네트워크 없이 다시 계산

- 후보는 업종 코드로만 검색한다. 가게 이름으로 고르거나 분기하지 않는다.
- 얻지 못한 값은 채우지 않고 사유별로 센다. 업종으로 추정한 실내 여부는 확보로 세지 않는다.
- 영업시간 80% 목표는 문화시설에만 적용한다(카카오 CT1, 관광명소 중 업종 경로가 박물관·미술관·도서관 등).
  카페·음식점과 그 밖의 관광명소(공원·자연·걷기길 등)는 확인 불가를 허용해 판정에서 빼고 수만 낸다. 판정은 "시간 정보 있음"(숫자 시각 범위·24시간·상시
  개방)으로 하며 문장 전체를 해석했다는 뜻은 아니다. 문화시설에 시간 정보가 없는데 조회 실패·미측정인 출처가
  하나라도 있으면(원문만 있어도) "보류"다.
- 표본은 카카오 정확도순 상위 장소라서 지역 전체의 확보율 추정이 아니다.
- 문화시설은 박물관·미술관, 도서관 표준데이터도 함께 본다. 공영주차장 표준데이터는 "주변 공영주차장"으로
  따로 세고 장소 자체의 주차 정보와 섞지 않는다.
- TourAPI는 TOURAPI_SERVICE_KEY(환경변수 또는 .env)가 있으면 함께 잰다.
- 화면에는 개수와 비율만 낸다. 장소 이름·좌표가 든 감사 파일과 원응답은 travel/.cache/s4/(Git 제외)에 둔다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from math import sqrt
from pathlib import Path

from .engine.conditions import haversine_m
from .engine.schemas import GeoPoint, PlaceInfo
from .providers.interface import ProviderError
from .providers.kakao import KakaoLocal, _urllib_transport
from .providers.recording import file_hashes, recording
from .providers.standarddata import DATASETS, StandardData
from .providers.tourapi import INTRO_FIELDS, TourApi

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "travel" / ".cache" / "s4"
KST = timezone(timedelta(hours=9))
CENTER = GeoPoint(lat=37.4915, lng=127.4875)      # 양평
RADIUS_M = 10_000
GROUPS = ("AT4", "CT1", "CE7", "FD6")             # 관광명소, 문화시설, 카페, 음식점
GROUP_NAMES = {"AT4": "관광명소", "CT1": "문화시설", "CE7": "카페", "FD6": "음식점"}
COUNT = 30
PAGE_SIZE, MAX_PAGES = 15, 3                      # 카카오 업종 검색 한도: 업종당 45곳
TARGET_HOURS = 0.8
MATCH_M = 200
AUDIT_M, NEARBY_SIZE = 500, 100                   # 감사·민감도용 TourAPI 후보 범위
SENSITIVITY_M = (200, 300, 500)
NAME_RULES = ("exact", "prefix", "contain")
# 이름: 지역 이름을 앞에서 떼고, 같거나 앞부분 일치(3글자 이하는 지점 표기만) 또는 전화+도로명주소 일치. 음식점 구분
RULE_VERSION = "v4-region-shortprefix-aux"
REGION = "양평군"                                  # 측정 지역(--region)
SHORT_NAME = 3                                     # 이 글자 수 이하인 이름은 앞부분 일치를 지점 표기에만 허용
BRANCH_SUFFIX = re.compile(r"[가-힣]{0,4}점")       # 본점, ○○점
PARKING_M = 200                                   # 주변 공영주차장 반경(--parking-radius)
CULTURE_WORDS = ("박물관", "미술관", "도서관", "전시", "기념관", "과학관", "갤러리")
SOURCES = {"tourapi": "TourAPI", "museum": "박물관·미술관 표준데이터", "library": "도서관 표준데이터"}
CLASSES = {"culture": "문화시설", "eatery": "카페·음식점", "other": "그 밖의 관광명소"}
EATERY = {"카페", "식당", "빵집"}                     # TourAPI에서는 음식점(39) 항목과만 맞춘다
FIELDS = (("hours", "영업시간"), ("parking", "주차"), ("rest", "쉬는날"))
LEVELS = ("info", "text", "none")                 # 판정 가능한 정보 / 원문만 / 없음
REASONS = {"no_data": "데이터 없음", "no_match": "매칭 실패", "failed": "조회 실패", "not_measured": "미측정"}
HOLD = ("failed", "not_measured")

_CLOCK = r"\d{1,2}\s*[:：]\s*\d{2}"
_HOUR = r"\d{1,2}\s*시(?:\s*\d{1,2}\s*분)?"
HOURS_PATTERN = re.compile(rf"(?:{_CLOCK}|{_HOUR})\s*(?:~|∼|～|-|–|부터)\s*(?:익일\s*|다음\s*날\s*)?(?:{_CLOCK}|{_HOUR})"
                           r"|24\s*시간(?!\s*(?:전|이내))|상시\s*(?:개방|이용|관람)")
PARKING_PATTERN = re.compile(r"가능|불가|있음|없음|무료|유료|\d+\s*(?:대|면)")


def level(key: str, text: str | None) -> str:
    """원문 → info(간단한 규칙으로 판정 가능) | text(원문만 있음) | none. 쉬는날은 원문 유무만 센다."""
    clean = re.sub(r"<[^>]*>", " ", text or "").strip()
    if not clean:
        return "none"
    pattern = {"hours": HOURS_PATTERN, "parking": PARKING_PATTERN}.get(key)
    return "info" if pattern and pattern.search(clean) else "text"


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float] | None:
    """비율 k/n의 Wilson 95% 신뢰구간. n=0이면 None(확인 불가)."""
    if n <= 0:
        return None
    p, z2 = k / n, z * z
    mid = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = z * sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, mid - half), min(1.0, mid + half)


# ---- 후보 ---------------------------------------------------------------------------
def candidates(local: KakaoLocal, center: GeoPoint = CENTER, count: int = COUNT) -> tuple[list, dict[str, str]]:
    """업종별 검색 결과를 번갈아 담아 (업종 코드, 장소, 원문 요약) count개 이하. 두 번째 값은 검색에 실패한 업종 → 오류 종류."""
    found: dict[str, list[tuple]] = {code: [] for code in GROUPS}
    errors: dict[str, str] = {}
    done, seen = set(), set()
    quota = -(-count // len(GROUPS))                  # 업종당 필요한 수(올림)
    for page in range(1, MAX_PAGES + 1):
        for code in GROUPS:
            if code in done:
                continue
            try:
                hits = local.category(code, center, radius_m=RADIUS_M, size=PAGE_SIZE, page=page)
            except ProviderError as exc:
                errors[code] = exc.kind
                done.add(code)
                continue
            new = [(place, info) for place, info in hits if place.place_id not in seen]
            seen.update(place.place_id for place, _ in new)
            found[code] += new
            if len(hits) < PAGE_SIZE or not new:
                done.add(code)
        # 모든 업종이 몫을 채웠거나 더 없고, 합계도 충분하면 그만
        if len(_interleave(found, count)) >= count and all(len(found[c]) >= quota or c in done for c in GROUPS):
            break
    return _interleave(found, count), errors


def _interleave(found: dict[str, list[tuple]], count: int) -> list[tuple]:
    longest = max((len(v) for v in found.values()), default=0)
    return [(code, *found[code][i]) for i in range(longest) for code in GROUPS if i < len(found[code])][:count]


# ---- 매칭 ---------------------------------------------------------------------------
def _norm(name: str | None, region: str = REGION) -> str:
    """괄호 내용을 빼고 글자·숫자만 남긴다. 앞의 지역 이름(양평, "양평군 ")은 뒤에 공백이 있거나 남는 글자가
    4자 이상일 때만 뗀다("양평시장"이 "시장"이 되지 않게)."""
    text = re.sub(r"\(.*?\)|\[.*?\]", "", (name or "").lower()).strip()
    stem = re.sub(r"(?<=..)[시군구]$", "", region.strip())
    if stem:
        suffix = region.strip()[len(stem):]
        head = re.escape(stem) + (rf"(?:{suffix}(?=\s))?" if suffix else "")
        found = re.match(head, text)
        if found:
            rest = text[found.end():]
            left = len(re.sub(r"[^0-9a-z가-힣]", "", rest))
            if left and (rest[0].isspace() or left > SHORT_NAME):
                text = rest
    return re.sub(r"[^0-9a-z가-힣]", "", text)


def _distance(place: PlaceInfo, item: dict) -> float | None:
    try:
        return haversine_m(place.location, GeoPoint(lat=float(item["mapy"]), lng=float(item["mapx"])))
    except (KeyError, TypeError, ValueError):
        return None


def _phone(value: str | None) -> str:
    digits = re.sub(r"\D", "", value or "")
    return digits if len(digits) >= 8 else ""


def _road(value: str | None) -> str:
    """도로명주소 비교용: 괄호와 쉼표 뒤를 빼고 시·도 이름(첫 마디)은 버린다."""
    words = re.sub(r"\(.*?\)|,.*", "", value or "").split()
    return "".join(words[1:]) if len(words) >= 3 and re.search(r"(로|길)\s*\d", " ".join(words)) else ""


def _same_contact(info: dict | None, phone: str | None, address: str | None) -> bool:
    """전화번호와 도로명주소가 둘 다 같을 때만 참(한쪽만 같으면 같은 건물의 다른 시설일 수 있다)."""
    if not info:
        return False
    mine = (_phone(info.get("phone")), _road(info.get("address")))
    return all(mine) and mine == (_phone(phone), _road(address))


def _same_name(a: str | None, b: str | None, name_rule: str, region: str = REGION) -> bool:
    short, long = sorted((_norm(a, region), _norm(b, region)), key=len)
    if not short:
        return False
    if name_rule == "prefix":
        if short == long or not long.startswith(short):
            return short == long
        return len(short) > SHORT_NAME or bool(BRANCH_SUFFIX.fullmatch(long[len(short):]))
    if name_rule == "contain":
        return short == long or (len(short) >= 3 and short in long)
    return short == long


def _reject(place: PlaceInfo, item: dict, radius_m: int, name_rule: str, kind_check: bool,
            info: dict | None = None, region: str = REGION) -> str | None:
    """이 항목을 같은 장소로 볼 수 없는 이유. 볼 수 있으면 None."""
    meters = _distance(place, item)
    if meters is None:
        return "좌표 없음"
    if meters > radius_m:
        return "거리 초과"
    kind = str(item.get("contenttypeid"))
    if kind not in INTRO_FIELDS:
        return "대상 아닌 타입"
    if kind_check and (kind == "39") != (place.category in EATERY):
        return "음식점 여부 불일치"
    if _same_name(place.name, item.get("title"), name_rule, region) or _same_contact(info, item.get("tel"), item.get("addr1")):
        return None
    return "이름 불일치"


def match(place: PlaceInfo, items: list[dict], radius_m: int = MATCH_M, name_rule: str = "prefix",
          kind_check: bool = True, info: dict | None = None, region: str = REGION) -> dict | None:
    """같은 장소로 볼 수 있는 TourAPI 항목 중 가장 가까운 것. 지점명에 든 시장·건물 이름처럼 이름 뒤쪽만
    겹치는 것은 기본 규칙(prefix)에서 다른 장소다."""
    fits = [it for it in items if _reject(place, it, radius_m, name_rule, kind_check, info, region) is None]
    return min(fits, key=lambda it: _distance(place, it)) if fits else None


# ---- 측정 ---------------------------------------------------------------------------
class _Tour:
    """장소 주변 목록과 소개정보를 한 번씩만 부른다. 실패도 기억하고 (단계, 오류 종류)를 센다."""

    def __init__(self, api: TourApi | None):
        self.api, self.errors, self.truncated = api, Counter(), 0
        self._intro: dict[str, tuple[dict | None, str | None]] = {}

    def nearby(self, place: PlaceInfo) -> tuple[list[dict], str | None]:
        if self.api is None:
            return [], "not_measured"
        try:
            items = self.api.nearby(place.location, AUDIT_M, NEARBY_SIZE)
        except ProviderError as exc:
            self.errors[f"locationBasedList2:{exc.kind}"] += 1
            return [], "failed"
        self.truncated += len(items) >= NEARBY_SIZE
        return items, None

    def intro(self, item: dict) -> tuple[dict | None, str | None]:
        cid = str(item.get("contentid"))
        if cid not in self._intro:
            try:
                self._intro[cid] = (self.api.intro(cid, str(item["contenttypeid"])), None)
            except ProviderError as exc:
                self.errors[f"detailIntro2:{exc.kind}"] += 1
                self._intro[cid] = (None, "failed")
        return self._intro[cid]


def _row_distance(place: PlaceInfo, row: dict) -> float | None:
    if row["lat"] is None or row["lng"] is None:
        return None
    return _distance(place, {"mapy": row["lat"], "mapx": row["lng"]})


def match_row(place: PlaceInfo, rows: list[dict], info: dict | None = None, radius_m: int = MATCH_M,
              region: str = REGION) -> dict | None:
    """표준데이터 행 중 같은 장소(반경 안 + 이름 규칙 또는 전화·도로명주소). 가장 가까운 것."""
    fits = []
    for row in rows:
        meters = _row_distance(place, row)
        if meters is not None and meters <= radius_m and (
                _same_name(place.name, row["name"], "prefix", region) or _same_contact(info, row["phone"], row["address"])):
            fits.append((meters, row))
    return min(fits, key=lambda x: x[0])[1] if fits else None


def is_culture(code: str, info: dict) -> bool:
    if code in ("CE7", "FD6"):
        return False
    return code == "CT1" or any(w in (info.get("kakao_category") or "") for w in CULTURE_WORDS)


class _Standard:
    """표준데이터 목록을 한 번씩만 받는다. 실패한 데이터셋은 오류 종류를 남긴다."""

    def __init__(self, api: StandardData | None):
        self.api, self.rows, self.errors = api, {}, {}
        if api is not None:
            for name in DATASETS:
                try:
                    self.rows[name] = api.rows(name)
                except ProviderError as exc:
                    self.errors[name] = exc.kind

    def state(self, name: str) -> str | None:
        return None if name in self.rows else "failed" if name in self.errors else "not_measured"


def _evaluate(place: PlaceInfo, items: list[dict], failure: str | None, tour: _Tour, std: _Standard | None = None,
              culture: bool = False, info: dict | None = None, **rule) -> dict:
    """한 후보의 매칭 결과와 항목별 {level, reason, source, by, pending}. pending은 판정 가능한 정보가 없는데
    조회 실패·미측정인 출처가 있어, 그 출처가 값을 줄 수도 있다는 표시다."""
    region = rule.get("region", REGION)
    item = None if failure else match(place, items, info=info, **rule)
    texts, why = {}, failure or ("no_match" if item is None else None)
    if item is not None:
        texts, why = tour.intro(item)
        texts = texts or {}
    sources = {"tourapi": (texts, why or "no_data")}              # 출처 → (원문, 비었을 때 사유)
    matched = {"tourapi": item is not None}
    if std is not None and culture:                               # 박물관·도서관 데이터는 문화시설에만 쓴다
        for name in ("museum", "library"):
            row = match_row(place, std.rows.get(name, []), info, region=region)
            matched[name] = row is not None
            sources[name] = (row or {}, std.state(name) or ("no_data" if row else "no_match"))
    detail_ok = (item is not None and why is None) or any(v for k, v in matched.items() if k != "tourapi")
    out = {"item": item, "matched": any(matched.values()), "sources": matched, "detail_ok": detail_ok, "fields": {}}
    for key, _ in FIELDS:
        fact = getattr(place, key, None)      # 카카오 로컬이 값을 주면 그대로 확보(지금 응답에는 없다)
        if fact is not None and fact.value is not None:
            out["fields"][key] = {"level": "info", "reason": None, "source": "kakao", "by": ["kakao"], "pending": False}
            continue
        # 주차는 장소 자체 정보(TourAPI)만 본다. 공영주차장은 따로 센다
        used = ["tourapi"] if key == "parking" else list(sources)
        levels = {name: level(key, sources[name][0].get(key)) for name in used}
        got = min(levels.values(), key=LEVELS.index)
        reason, whys = None, [sources[name][1] for name in used]
        pending = got != "info" and any(w in HOLD for w in whys)
        if got == "none":
            reason = next(r for r in ("failed", "not_measured", "no_data", "no_match") if r in whys)
        by = [name for name in used if got != "none" and levels[name] == got]
        out["fields"][key] = {"level": got, "reason": reason, "source": by[0] if by else None, "by": by,
                              "pending": pending}
    return out


def _public_parking(place: PlaceInfo, std: _Standard, radius_m: int) -> str:
    """주변 공영주차장: yes | no(데이터에 없음) | failed | not_measured."""
    state = std.state("parking")
    if state:
        return state
    near = (_row_distance(place, r) for r in std.rows["parking"] if r["public"])
    return "yes" if any(m is not None and m <= radius_m for m in near) else "no"


def _audit(place: PlaceInfo, items: list[dict], chosen: dict | None, info: dict | None = None,
           region: str = REGION) -> list[dict]:
    rows = []
    for item in sorted(items, key=lambda it: _distance(place, it) or float("inf")):
        meters = _distance(place, item)
        adopted = item is chosen
        reason = "채택" if adopted else _reject(place, item, MATCH_M, "prefix", True, info, region) or "더 가까운 후보 채택"
        rows.append({"contentid": item.get("contentid"), "title": item.get("title"),
                     "contenttypeid": item.get("contenttypeid"),
                     "distance_m": None if meters is None else round(meters), "adopted": adopted, "reason": reason})
    return rows


def _counts(rows: list[dict], key: str) -> dict:
    levels = Counter(r["fields"][key]["level"] for r in rows)
    reasons = Counter(r["fields"][key]["reason"] for r in rows if r["fields"][key]["reason"])
    return {**{lv: levels[lv] for lv in LEVELS}, "reasons": {k: reasons[k] for k in REASONS}}


def _audit_standard(place: PlaceInfo, std: _Standard, info: dict, parking_m: int, region: str = REGION) -> dict:
    out = {}
    for name in std.rows:
        radius = parking_m if name == "parking" else AUDIT_M
        chosen = None if name == "parking" else match_row(place, std.rows[name], info, region=region)
        near = [(m, r) for r in std.rows[name] if (m := _row_distance(place, r)) is not None and m <= radius]
        out[name] = [{"name": r["name"], "distance_m": round(m), "adopted": r is chosen,
                      **({"public": r["public"]} if name == "parking" else {})}
                     for m, r in sorted(near, key=lambda x: x[0])]
    return out


def _by_class(rows: list[dict], search_errors: dict) -> dict:
    out = {}
    for name in CLASSES:
        part = [r for r in rows if r["class"] == name]
        counts = _counts(part, "hours")
        n, info = len(part), counts["info"]
        verdict, pending = None, sum(r["fields"]["hours"]["pending"] for r in part)
        if name == "culture":
            held = bool(search_errors) or not n or pending > 0
            verdict = "보류" if held else "달성" if info / n >= TARGET_HOURS else "미달"
        out[name] = {"sample": n, **counts, "ci": wilson(info, n), "pending": pending, "verdict": verdict}
    return out


def measure(local: KakaoLocal, tour: TourApi | None = None, center: GeoPoint = CENTER, count: int = COUNT,
            audit: list | None = None, standard: StandardData | None = None, region: str = REGION,
            parking_m: int = PARKING_M) -> dict:
    """audit에 목록을 넘기면 후보별 감사 행(이름 포함)을 담는다. 반환값에는 이름·좌표가 없다."""
    picked, search_errors = candidates(local, center, count)
    api, std, rows, fetched = _Tour(tour), _Standard(standard), [], []
    for code, place, info in picked:
        items, failure = api.nearby(place)
        culture = is_culture(code, info)
        result = _evaluate(place, items, failure, api, std, culture, info, region=region)
        parking = _public_parking(place, std, parking_m)
        fetched.append((place, items, failure, info))
        indoor = "estimated" if "indoor_guess" in place.tags else "info" if place.indoor.value is not None else "none"
        kind = "eatery" if code in ("CE7", "FD6") else "culture" if culture else "other"
        rows.append({**result, "group": code, "class": kind, "indoor": indoor, "public_parking": parking})
        if audit is not None:
            audit.append({"place_id": place.place_id, "name": place.name, "group": code, "class": kind,
                          "matched": result["sources"], "fields": result["fields"], "public_parking": parking,
                          "tourapi_candidates": _audit(place, items, result["item"], info, region),
                          "standard_candidates": _audit_standard(place, std, info, parking_m, region)})
    total = len(rows)
    detail = [r for r in rows if r["detail_ok"]]
    groups = {}
    for code in GROUPS:
        part = [r for r in rows if r["group"] == code]
        groups[code] = {"sample": len(part), "matched": sum(r["matched"] for r in part),
                        **{key: _counts(part, key) for key, _ in FIELDS}}
    contribution = {name: {"matched": sum(r["sources"].get(name, False) for r in rows),
                           **{key: sum(name in r["fields"][key]["by"] and r["fields"][key]["level"] == "info" for r in rows)
                              for key in ("hours", "parking")},
                           "hours_only": sum(r["fields"]["hours"]["by"] == [name] and r["fields"]["hours"]["level"] == "info"
                                             for r in rows)} for name in SOURCES}
    datasets = {}
    for name, (title, number, _, _) in DATASETS.items():
        got = std.rows.get(name)
        datasets[name] = {"title": title, "id": number, "state": std.state(name) or "ok", "error": std.errors.get(name),
                          "rows": None if got is None else len(got),
                          "region_rows": None if got is None else sum(region in (r["address"] or "") for r in got)}
    errors = dict(api.errors)          # 아래 민감도 계산에서 생긴 오류는 sensitivity_errors로 따로 센다
    sensitivity = []
    if tour is not None:
        for radius in SENSITIVITY_M:
            for name_rule in NAME_RULES:
                for kind_check in (True, False):
                    alt = [_evaluate(p, items, f, api, info=i, radius_m=radius, name_rule=name_rule, kind_check=kind_check,
                                     region=region)
                           for p, items, f, i in fetched]
                    sensitivity.append({"radius_m": radius, "name": name_rule, "kind_check": kind_check,
                                        "matched": sum(r["matched"] for r in alt),
                                        "failed": sum(r["matched"] and not r["detail_ok"] for r in alt),
                                        **{k: sum(r["fields"][k]["level"] == "info" for r in alt) for k in ("hours", "parking")}})
    classes = _by_class(rows, search_errors)
    return {"total": total, "requested": count, "groups": groups, "search_errors": search_errors,
            "tourapi": tour is not None, "matched": sum(r["matched"] for r in rows), "detail_ok": len(detail),
            "fields": {key: _counts(rows, key) for key, _ in FIELDS},
            "filled": {key: _counts(detail, key) for key, _ in FIELDS},
            "indoor": dict(Counter(r["indoor"] for r in rows)),
            "classes": classes, "verdict": classes["culture"]["verdict"], "sources": contribution,
            "datasets": datasets, "region": region, "parking_radius_m": parking_m,
            "public_parking": dict(Counter(r["public_parking"] for r in rows)),
            "sensitivity": sensitivity, "errors": errors,
            "sensitivity_errors": dict(api.errors - Counter(errors)), "nearby_truncated": api.truncated,
            "calls": {"kakao_local": local.calls, "tourapi": tour.calls if tour else 0,
                      "standard": standard.calls if standard else 0}}


# ---- 보고 ---------------------------------------------------------------------------
def _pct(k: int, n: int, ci: bool = False) -> str:
    if not n:
        return f"{k}/0 (확인 불가)"
    text = f"{k}/{n} ({k / n:.0%})"
    if ci:
        low, high = wilson(k, n)
        text += f" [{low:.0%}–{high:.0%}]"
    return text


def report(result: dict) -> str:
    total = result["total"]
    if not total:
        return f"후보 0곳: 확보율 확인 불가, 판정 보류 (검색 실패: {result['search_errors'] or '없음, 결과 0건'})"
    matched, detail = result["matched"], result["detail_ok"]
    errors = {**result["errors"], **{f"표준데이터 {name}": d["error"] for name, d in result["datasets"].items() if d["error"]}}
    lines = [f"후보 {total}곳 (요청 {result['requested']}곳)",
             "표본: 카카오 정확도순 상위 표본 기준, 지역 전체 추정 아님",
             f"검색 실패 업종: {result['search_errors'] or '없음'} · 조회 오류: {errors or '없음'}"
             f" · 민감도 계산 중 오류: {result['sensitivity_errors'] or '없음'}",
             f"TourAPI: {'조회함' if result['tourapi'] else '미측정(키 없음)'}",
             "", "업종별 판정 (영업시간. [ ]는 Wilson 95% 신뢰구간)",
             "| 구분 | 표본 | 정보 있음 | 원문만 | 데이터 없음 | 매칭 실패 | 조회 실패 | 미측정 | 판정 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for name, label in CLASSES.items():
        c = result["classes"][name]
        waiting = f", 확인 대기 {c['pending']}곳" if c["pending"] else ""
        verdict = f"{c['verdict']} (목표 {TARGET_HOURS:.0%}{waiting})" if name == "culture" else "제외(확인 불가 허용)"
        lines.append(f"| {label} | {c['sample']} | {_pct(c['info'], c['sample'], True)} | {c['text']} | "
                     + " | ".join(str(c["reasons"][r]) for r in REASONS) + f" | {verdict} |")
    lines += ["", "출처별 기여 (확보 = 정보 있음. '단독'은 그 출처만 영업시간을 준 곳)",
              "| 출처 | 매칭 | 영업시간 | 영업시간 단독 | 주차 |", "|---|---|---|---|---|"]
    for name, label in SOURCES.items():
        c = result["sources"][name]
        d = result["datasets"].get(name)
        if d and d["state"] != "ok":
            lines.append(f"| {label} | 확인 불가 | 확인 불가 | 확인 불가 | — |")
        else:
            parking = c["parking"] if name == "tourapi" else "—"
            lines.append(f"| {label} | {c['matched']} | {c['hours']} | {c['hours_only']} | {parking} |")
    lines += ["", f"표준데이터 ({result['region']} 행 수는 주소에 지역 이름이 있는 행)"]
    for d in result["datasets"].values():
        if d["state"] == "ok":
            lines.append(f"- {d['title']}({d['id']}): 전체 {d['rows']}행, {result['region']} {d['region_rows']}행")
        elif d["error"] == "auth":
            lines.append(f"- 활용 신청 필요: {d['title']}({d['id']}) — 인증 오류라 실측하지 않음")
        else:
            lines.append(f"- {d['title']}({d['id']}): 확인 불가({d['error'] or '미측정'})")
    p = result["public_parking"]
    unknown = p.get("failed", 0) + p.get("not_measured", 0)
    lines.append(f"주변 공영주차장({result['parking_radius_m']}m, 장소 자체 주차와 별개): 있음 {p.get('yes', 0)}/{total}, "
                 f"데이터에 없음 {p.get('no', 0)}/{total}, 확인 불가 {unknown}/{total}")
    lines += ["", f"(a) 매칭률(어느 출처든): {_pct(matched, total, True)}", "",
             "(전체 표본 기준, [ ]는 Wilson 95% 신뢰구간. '정보 있음' 뒤 네 칸은 없음의 사유)",
             "| 항목 | 정보 있음 | 원문만 | 데이터 없음 | 매칭 실패 | 조회 실패 | 미측정 |", "|---|---|---|---|---|---|---|"]
    for key, label in FIELDS:
        f = result["fields"][key]
        info = "—(원문만 셈)" if key == "rest" else _pct(f["info"], total, True)
        lines.append(f"| {label} | {info} | {f['text']} | " + " | ".join(str(f["reasons"][r]) for r in REASONS) + " |")
    lines += ["", f"(b) 매칭되고 소개정보를 받은 {detail}곳 중 채움률", "| 항목 | 정보 있음 | 원문만 | 없음 |", "|---|---|---|---|"]
    for key, label in FIELDS:
        f = result["filled"][key]
        info = "—(원문만 셈)" if key == "rest" else _pct(f["info"], detail)
        lines.append(f"| {label} | {info} | {f['text']} | {f['none']} |")
    lines += ["", "업종별 (확보 수/표본 수)",
              "| 업종 | 매칭 | 영업시간 정보 | 영업시간 원문만 | 주차 정보 | 주차 원문만 | 쉬는날 원문 |", "|---|---|---|---|---|---|---|"]
    for code, g in result["groups"].items():
        n = g["sample"]
        cells = [g["matched"], g["hours"]["info"], g["hours"]["text"], g["parking"]["info"], g["parking"]["text"],
                 g["rest"]["text"]]
        lines.append(f"| {GROUP_NAMES[code]} | " + " | ".join(f"{c}/{n}" for c in cells) + " |")
    lines += ["", f"실내: 확인값 {result['indoor'].get('info', 0)}/{total}, 업종 추정 {result['indoor'].get('estimated', 0)}/{total}"]
    if result["sensitivity"]:
        lines += ["", "민감도 (TourAPI만, 매칭 반경·이름 규칙별, 전체 표본 기준)",
                  "| 반경 | 이름 규칙 | 음식점 구분 | 매칭 | 영업시간 정보 | 주차 정보 |", "|---|---|---|---|---|---|"]
        lines += [f"| {s['radius_m']}m | {s['name']} | {'함' if s['kind_check'] else '안 함'} | {s['matched']} | "
                  f"{s['hours']} | {s['parking']} |" for s in result["sensitivity"]]
    lines += ["", f"호출 수: {result['calls']} · 주변 목록이 {NEARBY_SIZE}건에서 잘린 후보: {result['nearby_truncated']}"]
    return "\n".join(lines)


# ---- 재현 기록·실행 ------------------------------------------------------------------
def _git(*args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-c", "safe.directory=*", *args], cwd=ROOT, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def run_record(result: dict, center: GeoPoint, raw_dir: Path, replay_of: str | None) -> dict:
    code = ("travel/measure_coverage.py", "travel/providers/tourapi.py", "travel/providers/kakao.py",
            "travel/providers/recording.py", "travel/providers/standarddata.py")
    status = _git("status", "--porcelain")
    hashes = file_hashes(raw_dir)
    return {"run_at_kst": datetime.now(KST).isoformat(timespec="seconds"), "replay_of": replay_of,
            "commit": _git("rev-parse", "HEAD"), "uncommitted_changes": None if status is None else bool(status),
            "code_sha256": {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in code},
            "center": {"lat": center.lat, "lng": center.lng},
            "kakao": {"endpoint": "v2/local/search/category.json", "category_group_codes": list(GROUPS),
                      "radius_m": RADIUS_M, "sort": "accuracy", "size": PAGE_SIZE, "max_page": MAX_PAGES},
            "tourapi": {"endpoints": ["KorService2/locationBasedList2", "KorService2/detailIntro2"],
                        "radius_m": AUDIT_M, "arrange": "E", "numOfRows": NEARBY_SIZE, "pageNo": 1},
            "standard": {"endpoints": {k: v[2] for k, v in DATASETS.items()}, "datasets": result["datasets"],
                         "region": result["region"], "public_parking_radius_m": result["parking_radius_m"]},
            "standard_errors": {k: d["error"] for k, d in result["datasets"].items() if d["error"]},
            "match": {"radius_m": MATCH_M, "rule_version": RULE_VERSION}, "count": result["requested"],
            "calls": result["calls"], "search_errors": result["search_errors"], "errors": result["errors"],
            "sensitivity_errors": result["sensitivity_errors"], "raw_files": len(hashes), "raw_sha256": hashes}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="S4 데이터 확보율 측정(카카오 로컬 업종 검색 + TourAPI)")
    parser.add_argument("--lat", type=float, default=CENTER.lat)
    parser.add_argument("--lng", type=float, default=CENTER.lng)
    parser.add_argument("--count", type=int, default=COUNT)
    parser.add_argument("--replay", type=Path, help="저장한 실행 폴더. 네트워크·키 없이 다시 계산한다")
    parser.add_argument("--region", default=REGION, help="측정 지역 이름(이름 비교에서 떼고, 표준데이터 행 수를 센다)")
    parser.add_argument("--parking-radius", type=int, default=PARKING_M)
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("--count는 1 이상이어야 합니다")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    run_dir = OUT_DIR / f"{datetime.now(KST):%Y%m%dT%H%M%S}-n{args.count}{'-replay' if args.replay else ''}"
    raw_dir = (args.replay or run_dir) / "raw"
    transport = recording(_urllib_transport, raw_dir, replay=args.replay is not None)
    if args.replay:
        local, tour = KakaoLocal("replay", transport=transport), TourApi("replay", transport=transport)
        before = args.replay / "run.json"
        failed = json.loads(before.read_text(encoding="utf-8")).get("standard_errors", {}) if before.exists() else {}
        standard = StandardData(["replay"], transport=transport, known_errors=failed)
    else:
        local, tour = KakaoLocal.from_env(transport=transport), TourApi.from_env(transport=transport)
        standard = StandardData.from_env(transport=transport)
    if local is None:
        print("KAKAO_REST_API_KEY가 없어 측정하지 않았습니다.")
        return 1
    center, audit = GeoPoint(lat=args.lat, lng=args.lng), []
    result = measure(local, tour, center=center, count=args.count, audit=audit, standard=standard,
                     region=args.region, parking_m=args.parking_radius)
    text = report(result)
    record = run_record(result, center, raw_dir, str(args.replay) if args.replay else None)
    run_dir.mkdir(parents=True, exist_ok=True)
    for name, body in (("audit.json", audit), ("run.json", record), ("result.json", result)):
        (run_dir / name).write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    (run_dir / "report.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    print(f"\n실행 {record['run_at_kst']} · commit {record['commit']} (미커밋 변경 {record['uncommitted_changes']}) · "
          f"원응답 {record['raw_files']}개\n기록·감사 파일: {run_dir}")
    return 0 if result["total"] and not result["search_errors"] and not result["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
