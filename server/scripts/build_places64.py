"""시연 장소 64곳(LG_Mate_64.xlsx)을 지역 파일 places64.json과 화면용 사진으로 바꾼다. 개발 A.

python scripts/build_places64.py <LG_Mate_64.xlsx 경로> [--report <저장소 밖 보고서.json>] [--dry-run]

읽는 것: 시트 5개(장소 DB, 사진 출처, 영상과 핀, 운영 정보, 시연 순서). 원본 xlsx는 읽기만 하고 복사·수정하지 않는다.
쓰는 것: travel/fixtures/places64.json, web/demo/assets/places/P<번호>.jpg(라이선스가 분명한 사진만),
        web/demo/assets/places/credits.json(새 사진 줄만 더함, 기존 16장 줄은 그대로).
외부 API는 부르지 않는다. 필요한 패키지: openpyxl, Pillow (저장소 의존성에 넣지 않았다. 이 스크립트를 돌릴 때만 필요).
근거: docs/iaynu/places-64.md.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIXTURE = REPO / "server" / "travel" / "fixtures" / "places64.json"
DEMO16 = REPO / "server" / "travel" / "fixtures" / "demo16.json"
PLACES_DIR = REPO / "web" / "demo" / "assets" / "places"

DAY = "2026-12-19"                      # 시트의 운영 정보 기준일(토요일, 동절기)
RECORDED_AT = DAY + "T00:00:00+09:00"
MAX_SIDE = 1000                         # 화면용 사진 긴 변 상한(px)
TARGET_BYTES = 150 * 1024               # 장당 목표 상한
THEME_KEY = {"비 오는 날 실내": "rain", "쉼 또는 자연 산책": "rest", "당일치기": "day", "바다": "sea"}

# 시트에는 contenttypeid가 없다. 주인 결정(관광지12·문화시설14·레포츠28·쇼핑38·음식점39만)에 맞춰 작업자가 장소마다 골랐다 [확인 필요].
# (유형, 엔진 업종). 업종은 policy.dwell_defaults에 있는 이름이고 docs/iaynu/region-fixture.md 4절 규칙을 따랐다.
TYPES = {
    "P109": (39, "빵집"), "P072": (14, "전시"), "P076": (12, "공원"), "P077": (12, "관광지"),
    "P201": (14, "전시"), "P202": (14, "전시"), "P203": (14, "전시"), "P204": (38, "쇼핑"),
    "P205": (14, "전시"), "P206": (14, "전시"), "P207": (14, "전시"), "P208": (14, "전시"),
    "P209": (39, "빵집"), "P210": (14, "전시"), "P211": (14, "전시"), "P212": (12, "관광지"),
    "P141": (12, "관광지"), "P139": (12, "산책"), "P142": (12, "관광지"), "P144": (12, "산책"),
    "P213": (12, "공원"), "P134": (39, "카페"), "P215": (12, "산책"), "P131": (12, "관광지"),
    "P217": (12, "공원"), "P218": (12, "관광지"), "P219": (12, "관광지"), "P220": (12, "관광지"),
    "P221": (12, "공원"), "P222": (12, "산책"), "P223": (12, "산책"), "P224": (12, "관광지"),
    "P019": (12, "관광지"), "P043": (14, "전시"), "P018": (12, "관광지"), "P021": (12, "관광지"),
    "P123": (39, "식당"), "P122": (39, "식당"), "P125": (39, "식당"), "P152": (39, "식당"),
    "P225": (12, "관광지"), "P226": (12, "산책"), "P227": (12, "관광지"), "P228": (38, "시장"),
    "P229": (12, "관광지"), "P230": (12, "관광지"), "P231": (14, "전시"), "P232": (39, "식당"),
    "P135": (12, "관광지"), "P136": (39, "식당"), "P156": (12, "해변"), "P161": (39, "카페"),
    "P057": (12, "해변"), "P056": (39, "식당"), "P061": (12, "해변"), "P063": (39, "식당"),
    "P237": (12, "관광지"), "P238": (12, "관광지"), "P239": (12, "관광지"), "P240": (12, "해변"),
    "P241": (38, "시장"), "P242": (12, "해변"), "P243": (12, "관광지"), "P244": (39, "식당"),
}

# 2026-12-19(토요일, 동절기) 하루 영업 구간. 시트 "영업·관람시간" 원문을 그날 기준으로 직접 읽었다.
# "24H" = 상시 개방(00:00~23:59, demo16과 같은 표기), None = 확인 불가(시트가 시간을 못 적었거나 점포별로 달라 하나로 못 정함).
# 닫는 시각은 운영 종료다(입장 마감이 아니다). 입장 마감·휴무는 provenance.ops에 시트 원문으로 남는다.
HOURS = {
    "P109": "08:00~22:00", "P072": "10:00~17:00", "P076": "09:00~18:00", "P077": "09:30~17:40",
    "P201": "09:30~21:00",   # 수·토 ~21:00
    "P202": "10:00~18:00", "P203": "09:30~18:00",
    "P204": "10:30~21:00",   # 금·토 ~21:00
    "P205": "09:00~18:00", "P206": "09:00~18:00", "P207": "09:00~18:00", "P208": "09:00~18:00",
    "P209": None,            # "08:00~21:30 또는 22:00"(출처 상이)라 하나로 못 정함
    "P210": "09:00~17:00",   # 11~2월 ~17:00
    "P211": "09:00~18:00",
    "P212": "09:00~21:30",   # 화~일 ~21:30
    "P141": "09:00~18:00", "P139": "24H", "P142": None, "P144": "24H",
    "P213": "10:00~21:00",   # 겨울 특설 [확인 필요: 시트도 토요일 연장 여부 확인 요청]
    "P134": "10:00~19:00",   # 토 ~19:00
    "P215": "09:00~17:00",   # 11~3월 ~17:00
    "P131": None,
    "P217": "09:00~21:00",   # 4~12월
    "P218": "08:00~17:00",   # 11~2월 ~17시(입장 마감 기준)
    "P219": "07:00~18:00",   # 겨울
    "P220": "09:00~18:00",
    "P221": "09:00~18:00",   # 11~2월 ~18:00
    "P222": "24H",
    "P223": "09:00~18:00",   # 그 외(5~8월이 아닌 달) ~18:00
    "P224": None,
    "P019": "09:00~21:00",   # 동절기 21시까지
    "P043": "10:00~18:00",   # 토요일 20시까지는 3~10월만
    "P018": "09:00~22:00", "P021": "09:00~22:00",
    "P123": "11:30~21:00",
    "P122": "08:00~10:00,11:00~15:00",   # 10~11시 휴식
    "P125": "11:00~21:00", "P152": "10:00~22:00",
    "P225": "09:00~18:00",   # 11~2월 ~18:00
    "P226": "24H", "P227": None, "P228": None,
    "P229": "09:00~18:00", "P230": "24H", "P231": "09:00~18:00", "P232": None,
    "P135": None, "P136": "10:00~17:00", "P156": "24H", "P161": "11:00~19:00",
    "P057": None,
    "P056": "10:00~25:00",   # 다음 날 01:00까지
    "P061": "24H", "P063": None, "P237": None,
    "P238": "09:30~21:00",   # 동절기 ~21:00
    "P239": "24H", "P240": "24H", "P241": None, "P242": "24H", "P243": "24H",
    "P244": "08:30~19:00",
}

# 병합 전에 뺀 사진(2026-12-20): 라이선스는 맞아도 올리지 않는다. 다시 올리려면 여기서 지운다.
PHOTO_HOLD = {"P156": "사진 제외(2026-12-20, 병합 전 뺌). 재확인 뒤 다시 올릴 수 있다"}
CC_RE = re.compile(r"^CC BY(-SA)? \d\.\d( kr)?$")


def need_packages():
    try:
        import openpyxl  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError as exc:
        sys.exit("openpyxl과 Pillow가 필요합니다(저장소 의존성에는 없음): %s" % exc)


def cell(v):
    """하이퍼링크 칸은 [글자, 주소]로 온다."""
    return v


def sheet_rows(ws, header_row=6, key_col=1):
    """표 머리(6행)를 이름으로 삼아 DB 번호가 있는 줄만 {머리: 값, "_row": 줄 번호} 목록으로."""
    header = [c.value for c in ws[header_row]]
    out = []
    for row in ws.iter_rows(min_row=header_row + 1):
        if row[key_col].value in (None, ""):
            continue
        item = {}
        for h, c in zip(header, row):
            if h in (None, "x"):
                continue
            v = c.value
            if c.hyperlink is not None and c.hyperlink.target:
                v = [v, c.hyperlink.target]
            item[h] = v
        item["_row"] = row[0].row
        out.append(item)
    return out


def link(v):
    """[글자, 주소] 또는 글자만 → {"text", "url"} 또는 None."""
    if v in (None, ""):
        return None
    if isinstance(v, list):
        return {"text": v[0], "url": v[1]}
    return {"text": v, "url": None}


def parse_hours(code):
    """HOURS 표 값 → [{open, close}, ...] 또는 None(확인 불가)."""
    if code is None:
        return None
    if code == "24H":
        code = "00:00~23:59"
    out = []
    for part in code.split(","):
        a, b = part.split("~")
        ah, am = map(int, a.split(":"))
        bh, bm = map(int, b.split(":"))
        day_b = DAY
        if bh >= 24:
            bh -= 24
            day_b = "2026-12-20"
        out.append({"open": "%sT%02d:%02d:00+09:00" % (DAY, ah, am), "close": "%sT%02d:%02d:00+09:00" % (day_b, bh, bm)})
    return out


def tags_for(kind, category, indoor, theme):
    """주제 엔진이 읽는 낱말. 시트 "유형"·추천 주제에서 작업자가 규칙으로 붙였다(시트에 없는 값) [확인 필요]."""
    tags = []
    if indoor is True:
        tags.append("실내")
    if category == "전시":
        tags.append("전시")
    if theme == "rest":
        tags.append("산책")
        if "대나무" in kind:
            tags += ["대숲", "숲"]
        elif any(w in kind for w in ("숲", "수목원", "정원")):
            tags.append("숲")
        if "강변" in kind:
            tags.append("강변 전망")
    elif theme == "day":
        if any(w in kind for w in ("유적", "궁궐", "성곽", "역사", "근대", "교량", "한옥")):
            tags += ["역사", "유적"]
        if any(w in kind for w in ("야경·유적", "교량·야경", "유적", "궁궐")):
            tags.append("문화재")
    elif theme == "sea":
        tags.append("바다")
        if category == "해변":
            tags.append("해변")
        if any(w in kind for w in ("해안", "항구", "섬", "바다")):
            tags.append("해안")
    out = []
    for t in tags:
        if t not in out:
            out.append(t)
    return out


def fact(value, source="team_survey"):
    if value is None:
        return {"value": None, "source": "none", "fetched_at": RECORDED_AT}
    return {"value": value, "source": source, "fetched_at": RECORDED_AT}


NEAR_M, NEAR_KMH, FAR_KMH = 30_000, 40.0, 80.0   # 서버 추정식과 같다(travel/providers/fixture.py leg_seconds)


def estimate_leg(a, b):
    """직선거리 × 1.3, 도로 거리 앞 30km는 40km/h·넘는 부분은 80km/h(주인 결정 2026-12-21). 30km 이하는 demo16과
    같은 식(평균 40km/h)이다. 서버의 구간 추정(estimate_leg)과 글자 그대로 같다. (a, b) = (lat, lng)."""
    lat1, lng1, lat2, lng2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    m = round(2 * 6_371_000 * math.asin(math.sqrt(h)) * 1.3)
    near = min(m, NEAR_M)
    return {"s": round(near / (NEAR_KMH / 3.6) + (m - near) / (FAR_KMH / 3.6)), "m": m}


# ---- 사진 -----------------------------------------------------------------------------------

def photo_verdict(row):
    """사진 출처 시트 한 줄 → (올려도 되는가, 이유). 라이선스 이름·작가·원본 URL이 모두 분명한 CC만 올린다."""
    lic = row.get("라이선스")
    lic_text = lic[0] if isinstance(lic, list) else lic
    author = (row.get("작가·기관·채널") or "").strip()
    src = row.get("원본 URL")
    if not lic_text or not CC_RE.match(str(lic_text).strip()):
        return False, "라이선스 불분명(%s)" % (lic_text or "비어 있음")
    if not author or "작가 미상" in author or "채널" in author:
        return False, "작가 불분명(%s)" % (author or "비어 있음")
    if not src:
        return False, "원본 URL 없음"
    return True, ""


def shrink(raw):
    """원본 바이트 → 화면용 JPEG 바이트. 긴 변 MAX_SIDE 이하, 메타데이터(EXIF·GPS·색 프로필) 없음, 장당 TARGET_BYTES 목표."""
    from PIL import Image, ImageCms, ImageOps

    img = Image.open(io.BytesIO(raw))
    img = ImageOps.exif_transpose(img)
    profile = img.info.get("icc_profile")
    if profile and img.mode in ("RGB", "RGBA", "CMYK", "P", "L"):
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            dst = ImageCms.createProfile("sRGB")
            base = img.convert("RGBA") if img.mode in ("RGBA", "P") else img
            img = ImageCms.profileToProfile(base, src, dst, outputMode="RGBA" if base.mode == "RGBA" else "RGB")
        except Exception:  # 프로필을 못 읽으면 그림 그대로 sRGB로 본다
            pass
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    side = MAX_SIDE
    while True:
        w, h = img.size
        scale = min(1.0, side / max(w, h))
        work = img.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS) if scale < 1 else img
        for quality in (85, 80, 75, 70, 65, 60, 55):
            buf = io.BytesIO()
            work.save(buf, "JPEG", quality=quality, optimize=True)
            if buf.tell() <= TARGET_BYTES:
                return buf.getvalue(), work.size, quality
        if side <= 640:
            return buf.getvalue(), work.size, 55   # 더 줄여도 목표에 못 미치면 마지막 값을 쓴다(보고서에 크기가 남는다)
        side -= 100


def embedded_photos(ws_photo):
    """사진 출처 시트의 그림 → {DB 번호: 원본 바이트}. 그림의 앵커 줄로 DB 번호 칸을 찾는다."""
    out = {}
    for img in ws_photo._images:
        row = img.anchor._from.row + 1
        db_no = ws_photo.cell(row=row, column=2).value
        if db_no in out:
            sys.exit("같은 줄에 그림이 둘 이상입니다: %s" % db_no)
        out[db_no] = img._data()
    return out


# ---- 본체 -----------------------------------------------------------------------------------

def build(xlsx, dry_run=False):
    import openpyxl

    wb = openpyxl.load_workbook(xlsx)   # 읽기만 한다
    db = sheet_rows(wb["장소 DB"])
    photo_rows = {r["DB 번호"]: r for r in sheet_rows(wb["사진 출처"])}
    video_rows = {r["DB 번호"]: r for r in sheet_rows(wb["영상과 핀"])}
    ops_rows = {r["DB 번호"]: r for r in sheet_rows(wb["운영 정보"])}
    order_rows = sheet_rows(wb["시연 순서"], key_col=1)   # 이 시트는 DB 번호 칸이 없고 "지역"이 1번 칸이다
    media = embedded_photos(wb["사진 출처"])

    ids = [r["DB 번호"] for r in db]
    assert len(ids) == 64 and len(set(ids)) == 64, "장소 64곳·중복 없음"
    for name, rows in (("사진 출처", photo_rows), ("영상과 핀", video_rows), ("운영 정보", ops_rows)):
        assert set(rows) == set(ids), name + " 시트의 DB 번호가 장소 DB와 다릅니다"
    assert set(media) == set(ids), "그림 64장이 DB 번호와 맞지 않습니다"
    assert set(TYPES) == set(ids) and set(HOURS) == set(ids), "유형·영업시간 표가 64곳과 다릅니다"

    saved = [r["DB 번호"] for r in db if r["역할"] == "찜"]
    by_course = defaultdict(list)
    for r in db:
        by_course[r["코스 ID"]].append(r)
    assert len(by_course) == 16 and all(len(v) == 4 for v in by_course.values())
    assert len(saved) == 16

    places, report_photos = [], []
    for r in db:
        pid = r["DB 번호"]
        ctype, category = TYPES[pid]
        theme = THEME_KEY[r["추천 주제"]]
        sheet_indoor = r["실내외"]
        indoor = True if sheet_indoor == "실내" else False if sheet_indoor == "실외" else None   # 실내·실외 섞임 = 확인 불가
        intervals = parse_hours(HOURS[pid])
        ops, vid, ph = ops_rows[pid], video_rows[pid], photo_rows[pid]
        # 시트 내부 일치 점검: 세 시트의 실내외·시간 칸이 같아야 한다
        assert (ops["실내외"], ops["영업·관람시간"]) == (sheet_indoor, r["영업·관람시간"]), pid
        ok, why = photo_verdict(ph)
        if pid in PHOTO_HOLD:
            ok, why = False, PHOTO_HOLD[pid]
        lic = ph["라이선스"]
        lic = lic[0] if isinstance(lic, list) else lic
        lic_url = ph["라이선스"][1] if isinstance(ph["라이선스"], list) else ph.get("라이선스 URL")
        original = ph["원본"][1] if isinstance(ph["원본"], list) else ph.get("원본 URL")
        photo = {"file": None, "status": "올림" if ok else "올리지 않음", "reason": why or None,
                 "author": ph["작가·기관·채널"], "license": lic, "license_url": lic_url, "source_url": ph.get("원본 URL") or original}
        report_photos.append({"db_no": pid, "name": r["장소명"], "ok": ok, "reason": why, "author": ph["작가·기관·채널"],
                              "license": lic, "license_url": lic_url, "source_url": ph.get("원본 URL"), "sheet_file": ph["사진 파일명"],
                              "original_bytes": len(media[pid])})
        places.append({
            "place_id": pid,
            "name": r["장소명"],
            "category": category,
            "location": {"lat": r["위도"], "lng": r["경도"]},
            "indoor": fact(indoor),
            "hours": {"value": intervals, "source": "team_survey" if intervals is not None else "none", "fetched_at": RECORDED_AT},
            "tags": tags_for(r["유형"], category, indoor, theme),
            "source_kind": "search",
            "provenance": {
                "provider": "시연 장소 표 LG_Mate_64.xlsx(시트 5개, %s 기준)" % DAY,
                "db_no": pid,
                "contenttypeid": str(ctype),
                "contenttype_basis": "시트에 유형 번호 없음. 작업자가 장소마다 고름 [확인 필요]",
                "address": r["주소"],
                "region": r["지역"],
                "course_id": r["코스 ID"],
                "demo_theme": theme,
                "role": r["역할"],
                "distance_from_saved_km": r["직선거리(km)"],
                "kind": r["유형"],
                "feature": r["장소 특징"],
                "coord_basis": r["좌표 기준"],
                "sheet_indoor": sheet_indoor,
                "sheet_hours_status": r["시간 확인"],
                "hours_text": r["영업·관람시간"],
                "hours_checked": "%s 기준. 방문 전 재확인이 필요하다" % DAY,
                "legacy_id": r.get("자료 ID"),
                "legacy_name": r.get("기존 장소명"),
                "selection": r["선정 구분"],
                "legacy_theme": r.get("기존 추천 주제"),
                "saved_place": r["찜 장소 ID"],
                "photo_file": None,
                "photo": photo,
                "ops": {
                    "notes": ops["휴무와 유의사항"],
                    "source": link(ops["확인 자료"]),
                    "compare": link(ops.get("비교")),
                    "position_source": link(ops.get("위치 출처")),
                },
                "video": {
                    "program": vid["프로그램·채널"], "summary": vid["영상 요약"], "kind": vid["종류"],
                    "main": link(vid["주 영상"]), "main_start_s": vid["시작 초"], "main_title": vid["영상 원제"],
                    "extra": link(vid.get("추가 영상")), "extra_start_s": vid.get("추가 초"), "extra_title": vid.get("추가 영상 원제"),
                    "extra_note": vid.get("추가 자료 설명"), "whole": link(vid.get("원본 영상")),
                },
            },
        })

    # 시연 순서 시트와 장소 DB 대조(찜·주변 3곳·코스 ID)
    names = {p["name"]: p["place_id"] for p in places}
    courses = []
    for o in order_rows:
        cid = o["코스 ID"]
        group = by_course[cid]
        want_saved = next(g["장소명"] for g in group if g["역할"] == "찜")
        near = [o["주변 추천 1"], o["주변 추천 2"], o["주변 추천 3"]]
        assert o["영상 속 찜 장소"] == want_saved, cid
        assert sorted(near) == sorted(g["장소명"] for g in group if g["역할"] != "찜"), cid
        courses.append({
            "course_id": cid, "region": o["지역"], "theme": THEME_KEY[o["추천 주제"]], "theme_title": o["추천 주제"],
            "saved": names[want_saved], "nearby": [names[n] for n in near], "video": link(o["영상"]),
            "visit_order": o["추천 방문 순서"], "adjust_note": o["일정 조정 기준"],
        })
    assert [c["course_id"] for c in courses] == sorted(by_course)

    # 지역 점: 지역마다 장소 4곳 평균 좌표(demo16의 경주 점과 같은 방식)
    points = {}
    demo16 = json.loads(DEMO16.read_text(encoding="utf-8"))
    points["home"] = dict(demo16["points"]["home"])
    destinations = {}
    for cid, group in sorted(by_course.items()):
        points[cid] = {"lat": sum(g["위도"] for g in group) / 4, "lng": sum(g["경도"] for g in group) / 4}
        destinations[group[0]["지역"]] = cid

    # 이동 시간(추정): 지역 안 모든 방향(지역 점 + 4곳), 집 ↔ 지역 점, 집 ↔ 모든 장소. 지역 사이 구간은 넣지 않는다.
    loc = {k: (v["lat"], v["lng"]) for k, v in points.items()}
    loc.update({p["place_id"]: (p["location"]["lat"], p["location"]["lng"]) for p in places})
    pairs = []
    for cid, group in sorted(by_course.items()):
        nodes = [cid] + [g["DB 번호"] for g in group]
        pairs += [(a, b) for a in nodes for b in nodes if a != b]
    for k in loc:
        if k != "home":
            pairs += [("home", k), (k, "home")]
    legs = {"%s>%s" % (a, b): estimate_leg(loc[a], loc[b]) for a, b in pairs}

    fixture = {
        "note": "시연 장소 64곳(16개 지역 × 찜 1곳 + 주변 3곳) 지역 파일. 시연 서버가 기본으로 읽지 않는다(TRAVEL_FIXTURE=places64.json으로만). "
                "이름·주소·좌표·실내외·영업시간·영상·사진 출처는 시연 장소 표 LG_Mate_64.xlsx를 옮겼다. 영업시간은 day(2026-12-19, 토요일, 동절기) "
                "하루 구간이며 방문 전 재확인이 필요하다. 시트가 시간을 못 적었거나 점포별로 다른 곳은 hours.value가 null(확인 불가)이다. "
                "이동 시간·거리는 추정값이다(legs_source). 출발·귀가는 demo16과 같은 점이고 시트에 없다. 자세한 내용은 docs/iaynu/places-64.md.",
        "recorded_at": RECORDED_AT,
        "day": DAY,
        "home": "home",
        "destinations": destinations,
        "saved": saved,
        "points": points,
        "home_name": demo16["home_name"],
        "home_address": demo16["home_address"],
        "demo_themes": {k: [p["place_id"] for p in places if p["provenance"]["demo_theme"] == k] for k in ("rain", "rest", "day", "sea")},
        "courses": courses,
        "places": places,
        "legs": legs,
        "legs_source": "estimate",
        "legs_note": "직선거리 × 1.3, 도로 거리 앞 30km는 40km/h·그 뒤는 80km/h 추정. 지역 안(지역 점 + 4곳) 모든 방향, 집 ↔ 지역 점·모든 장소만 넣었다. 지역 사이 구간은 없다(없으면 엔진은 녹화되지 않은 구간으로 본다)",
        "weather": [],
        "preloaded": [],
        "source": "LG_Mate_64.xlsx(시트: 장소 DB, 사진 출처, 영상과 핀, 운영 정보, 시연 순서)",
    }
    return fixture, media, report_photos, demo16


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("xlsx")
    ap.add_argument("--report", help="저장소 밖에 쓸 보고서 JSON(사진 전·후 크기, 올리지 않은 사진 목록)")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 요약만 낸다")
    args = ap.parse_args()
    need_packages()
    fixture, media, photos, demo16 = build(args.xlsx)

    before = after = 0
    uploaded = []
    for ph, place in zip(photos, fixture["places"]):
        before += ph["original_bytes"]
        if not ph["ok"]:
            continue
        data, size, quality = shrink(media[ph["db_no"]])
        name = ph["db_no"] + ".jpg"
        ph.update({"file": name, "bytes": len(data), "size": size, "quality": quality})
        after += len(data)
        place["provenance"]["photo_file"] = name
        place["provenance"]["photo"]["file"] = name
        uploaded.append((name, data, ph))
    print("장소 %d, 사진 올림 %d / 올리지 않음 %d, 원본 합계(64장) %.1f MB, 올리는 사진 원본 %.1f MB → 화면용 %.2f MB" % (
        len(fixture["places"]), len(uploaded), len(photos) - len(uploaded), before / 1e6,
        sum(p["original_bytes"] for p in photos if p["ok"]) / 1e6, after / 1e6))
    if args.report:
        Path(args.report).write_text(json.dumps({"photos": photos, "total_original_bytes": before, "total_after_bytes": after},
                                                ensure_ascii=False, indent=1), encoding="utf-8")
    if args.dry_run:
        return

    PLACES_DIR.mkdir(parents=True, exist_ok=True)
    for name, data, _ in uploaded:
        (PLACES_DIR / name).write_bytes(data)
    credits_path = PLACES_DIR / "credits.json"
    credits = json.loads(credits_path.read_text(encoding="utf-8"))
    for name, _, ph in uploaded:
        p = next(x for x in fixture["places"] if x["place_id"] == ph["db_no"])
        credits["photos"][ph["db_no"]] = {
            "file": name, "name": ph["name"], "db_no": ph["db_no"], "set": "places64",
            "author": ph["author"], "license": ph["license"], "license_url": ph["license_url"],
            "source_url": ph["source_url"],
            "modified": "화면용으로 축소·재압축(긴 변 %dpx 이하, JPEG, 메타데이터 제거)" % MAX_SIDE,
        }
    credits_path.write_text(json.dumps(credits, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    FIXTURE.write_text(json.dumps(fixture, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("썼다:", FIXTURE.relative_to(REPO), ", 사진", len(uploaded), "장, credits.json")


if __name__ == "__main__":
    main()
