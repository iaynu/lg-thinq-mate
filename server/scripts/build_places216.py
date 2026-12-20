"""시연 장소 216곳(LG_Mate_216.zip)을 지역 파일 places216.json으로 바꾼다. 개발 A.

python scripts/build_places216.py <LG_Mate_216.zip 또는 풀어 둔 폴더> [--report <저장소 밖 보고서.json>] [--dry-run] [--places-dir <사진 폴더>]

읽는 것: LG_Mate_216.json(DB 번호가 고유 키), regions.json, 사진출처.csv, photos/(사진 원본). base/ 보관본(기존 20곳)은 216곳에 이미
        들어 있어 읽지 않는다. 원본은 읽기만 하고 복사·수정하지 않는다(zip이면 풀지도 않는다).
쓰는 것: travel/fixtures/places216.json,
        web/demo/assets/places/P<번호>.jpg(아직 올라가지 않은 사진 전부: 라이선스가 분명한 CC 사진은 set "places216",
        재사용 조건 미확인 사진은 주인 결정(2026-12-20)에 따라 set "places216-unverified"로. FACE_HOLD에 적은 사진은 뺀다(지금은 비어 있음). 간판 번호가 읽히는 P465는 PHOTO_BLUR로 먼저 흐려 올린다),
        web/demo/assets/places/credits.json(새로 올린 사진 줄만 더함. #136이 올린 줄은 그대로. 미확인 줄은 CSV 값을 사실 그대로 적는다).
외부 API·원본 페이지는 부르지 않는다. 라이선스는 사진출처.csv 값을 그대로 믿는다. 필요한 패키지: Pillow(저장소 의존성에는 없다).
근거: docs/iaynu/places-216.md. 장소 64곳 변환(build_places64.py)의 규칙·표를 다시 쓴다.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_places64 as b64  # noqa: E402  (유형·영업시간 표, 추정 이동 시간, 사진 줄이기를 같은 값으로 쓴다)

REPO = HERE.parents[1]
FIXTURES = REPO / "server" / "travel" / "fixtures"
FIXTURE = FIXTURES / "places216.json"
PLACES64 = FIXTURES / "places64.json"
DEMO16 = FIXTURES / "demo16.json"
PLACES_DIR = REPO / "web" / "demo" / "assets" / "places"

DAY = b64.DAY                           # 2026-12-19(토요일, 동절기). places64·demo16과 같은 날
RECORDED_AT = b64.RECORDED_AT
SOURCE_DAY = "2026-12-20"               # 원본 조회일
THEMES = ("근교 나들이", "자연과 힐링", "바다와 드라이브", "실내 나들이", "역사와 문화", "체험과 액티비티")
CC_RE = re.compile(r"^CC BY(-SA)? \d\.\d( kr)?$")
PD_RE = re.compile(r"^(CC0 1\.0|퍼블릭 도메인|Public Domain)$", re.I)
UNVERIFIED_SET = "places216-unverified"
UNVERIFIED_NOTE = "권리 확인 전 시연용. 공개 저장소에 올라가 있음. 시연 뒤 확인·정리"
# 올리지 않을 사진(번호 -> 사유). 주인 결정(2026-12-20, "제외하지 말고 이대로 올려")으로 지금은 비어 있다. 다시 빼려면 여기에 적는다.
FACE_HOLD = {}
# 얼굴이 크게 나왔지만 주인 결정으로 그대로 올리는 사진(눈으로 확인한 목록). credits 줄 note에 사실대로 적는다.
FACES_SHOWN = {
    "P122": "방송 출연자 3명", "P123": "방송 출연자 3명", "P125": "방송 출연자 3명", "P152": "방송 출연자 3명",
    "P224": "여성 2명", "P228": "남성 노인 1명", "P232": "방송 출연자 2명",
}
FACES_NOTE = "얼굴이 보임(방송 출연자 등), 권리 확인 전 시연용. 사진 속 인물은 이 프로젝트와 무관하며 출연·추천·제휴를 뜻하지 않는다"
# 올리기 전에 흐리게 처리하는 곳(원본 가로·세로 비율 0~1의 (왼, 위, 오른, 아래)). 시연 16곳 사진 때와 같은 사유(간판에 적힌 휴대전화 번호).
PHOTO_BLUR = {
    "P465": {"boxes": [(0.114, 0.366, 0.293, 0.420)], "what": "간판 전화번호"},
}
# 사진 안에 찍힌 표시(눈으로 읽은 것만). 블로그 이름이 있으면 "blog", 그 밖의 이름·기관·업체 표시는 "other". 시연 뒤 확인할 때 먼저 본다.
PHOTO_MARKS = {
    "blog": ["P305", "P306", "P337", "P367", "P371", "P378", "P383", "P384", "P390", "P425", "P452", "P461", "P462", "P465"],
    "other": {"P308": "업체 이름 표시", "P319": "인스타그램", "P322": "인천투어", "P340": "다님 기수 이름 표시", "P375": "트래블리더 기수 이름 표시",
              "P379": "업체 이름 표시", "P389": "'출처: 업체 이름' 표시", "P393": "인천투어", "P444": "다님 기수 이름 표시",
              "P449": "트래블리더 기수 이름 표시"},
}
# 간판·광고에 적힌 휴대전화 번호가 읽히지만 흐리지 않고 올린 사진(영업용인지 개인 번호인지는 사진으로 가릴 수 없다). 시연 뒤 확인 때 먼저 본다.
#  - P342: 주인 결정 2026-12-20 "번호 있어도 그냥 진행해".
#  - P449: P342와 같은 종류라 같은 방식으로 처리하고 주인에게 알렸다(주인이 P449를 직접 보고 정한 것은 아니다).
PHONE_VISIBLE = {"P342": "트럭 옆면 광고에 적힌 휴대전화 번호", "P449": "가게 간판 두 곳의 휴대전화 번호"}


def decorate_unverified_row(row, pid):
    """권리 확인 전 줄의 note와 표시 칸을 규칙대로 (다시) 만든다. 같은 입력이면 같은 결과다."""
    note = UNVERIFIED_NOTE
    for k in ("people", "consent", "blurred", "mark", "phone_visible"):
        row.pop(k, None)
    if pid in FACES_SHOWN:
        note += ". " + FACES_NOTE
        row["people"] = FACES_SHOWN[pid] + " 얼굴 식별 가능"
        row["consent"] = False
    if pid in PHOTO_BLUR:
        note += ". %s를 흐리게 처리한 판(흐린 뒤 번호가 읽히지 않는 것을 확인함)" % PHOTO_BLUR[pid]["what"]
        row["blurred"] = PHOTO_BLUR[pid]["what"]
    if pid in PHONE_VISIBLE:
        note += ". 사진에 %s가 읽힘(흐리지 않음), 시연 뒤 확인 시 우선" % PHONE_VISIBLE[pid]
        row["phone_visible"] = PHONE_VISIBLE[pid]
    if pid in PHOTO_MARKS["blog"]:
        note += ". 사진에 블로그 이름 표시 있음, 시연 뒤 확인 시 우선"
        row["mark"] = "블로그"
    elif pid in PHOTO_MARKS["other"]:
        note += ". 사진에 출처 표시 있음(%s), 시연 뒤 확인 시 우선" % PHOTO_MARKS["other"][pid]
        row["mark"] = PHOTO_MARKS["other"][pid]
    if pid in b64.PHOTO_HOLD:
        note += ". CSV의 라이선스 칸은 CC지만 #136이 병합 전에 뺀 사진이라 확인 완료로 보지 않는다"
    row["note"] = note


SAME_PHOTO_MAX_DIFF = 3.0               # 이미 올라간 사진과 같은 사진인지(24x24 회색 평균 차이, 0~255)

# ---- 유형(contenttypeid)과 업종 ---------------------------------------------------------------
# 시트에 유형 번호가 없다. 주인 결정(관광지12·문화시설14·레포츠28·쇼핑38·음식점39만)에 맞춰 작업자가 장소마다 골랐다 [확인 필요].
# 기존 64곳과 겹치는 48곳은 build_places64.TYPES와 같다. 새 168곳만 여기 둔다. (유형, 엔진 업종)
TYPES_NEW = {
    "P301": (12, "관광지"), "P302": (12, "공원"), "P303": (38, "시장"), "P304": (14, "전시"), "P305": (39, "식당"),
    "P306": (14, "전시"), "P307": (12, "관광지"), "P308": (39, "식당"), "P309": (12, "관광지"), "P310": (12, "관광지"),
    "P311": (12, "관광지"), "P312": (12, "공원"), "P313": (39, "카페"), "P314": (12, "산책"), "P315": (12, "공원"),
    "P316": (12, "관광지"), "P317": (12, "관광지"), "P318": (12, "공원"), "P319": (39, "카페"), "P320": (12, "관광지"),
    "P321": (39, "카페"), "P322": (38, "시장"), "P323": (12, "관광지"), "P324": (12, "관광지"), "P325": (12, "해변"),
    "P326": (12, "관광지"), "P327": (12, "산책"), "P328": (12, "관광지"), "P329": (39, "카페"), "P330": (12, "관광지"),
    "P331": (12, "관광지"), "P332": (12, "관광지"), "P333": (12, "관광지"), "P334": (14, "전시"), "P335": (12, "관광지"),
    "P336": (14, "전시"), "P337": (39, "식당"), "P338": (12, "해변"), "P339": (12, "관광지"), "P340": (12, "산책"),
    "P341": (12, "관광지"), "P342": (39, "식당"), "P343": (12, "관광지"), "P344": (12, "산책"), "P345": (12, "산책"),
    "P346": (39, "식당"), "P347": (14, "전시"), "P348": (12, "관광지"), "P349": (12, "관광지"), "P350": (12, "관광지"),
    "P351": (39, "카페"), "P352": (14, "전시"), "P353": (12, "산책"), "P354": (12, "관광지"), "P355": (12, "관광지"),
    "P356": (39, "식당"), "P357": (12, "관광지"), "P358": (12, "해변"), "P359": (12, "관광지"), "P360": (12, "관광지"),
    "P361": (12, "관광지"), "P362": (12, "공원"), "P363": (12, "관광지"), "P364": (12, "관광지"), "P365": (12, "해변"),
    "P366": (12, "관광지"), "P367": (12, "공원"), "P368": (12, "관광지"), "P369": (12, "해변"), "P370": (12, "산책"),
    "P371": (39, "카페"), "P372": (12, "관광지"), "P373": (12, "관광지"), "P374": (14, "전시"), "P375": (12, "관광지"),
    "P376": (12, "관광지"), "P377": (14, "전시"), "P378": (14, "전시"), "P379": (12, "관광지"), "P380": (14, "전시"),
    "P381": (14, "전시"), "P382": (38, "쇼핑"), "P383": (39, "카페"), "P384": (39, "식당"), "P385": (12, "관광지"),
    "P386": (38, "쇼핑"), "P387": (14, "문화시설"), "P388": (14, "전시"), "P389": (39, "카페"), "P390": (39, "식당"),
    "P391": (14, "전시"), "P392": (12, "관광지"), "P393": (14, "전시"), "P394": (14, "전시"), "P395": (39, "식당"),
    "P396": (14, "문화시설"), "P397": (12, "관광지"), "P398": (14, "전시"), "P399": (14, "전시"), "P400": (38, "시장"),
    "P401": (38, "쇼핑"), "P402": (39, "식당"), "P403": (14, "전시"), "P404": (14, "전시"), "P405": (39, "카페"),
    "P406": (14, "전시"), "P407": (14, "전시"), "P408": (14, "문화시설"), "P409": (12, "관광지"), "P410": (12, "관광지"),
    "P411": (14, "전시"), "P412": (12, "관광지"), "P413": (12, "관광지"), "P414": (12, "관광지"), "P415": (14, "전시"),
    "P416": (12, "관광지"), "P417": (38, "시장"), "P418": (39, "카페"), "P419": (12, "관광지"), "P420": (12, "관광지"),
    "P421": (12, "관광지"), "P422": (12, "관광지"), "P423": (14, "전시"), "P424": (38, "시장"), "P425": (12, "산책"),
    "P426": (14, "전시"), "P427": (12, "공원"), "P428": (14, "전시"), "P429": (12, "관광지"), "P430": (12, "관광지"),
    "P431": (12, "관광지"), "P432": (39, "식당"), "P433": (28, "레포츠"), "P434": (12, "해변"), "P435": (39, "식당"),
    "P436": (12, "해변"), "P437": (12, "관광지"), "P438": (12, "공원"), "P439": (12, "관광지"), "P440": (28, "레포츠"),
    "P441": (12, "산책"), "P442": (12, "관광지"), "P443": (38, "시장"), "P444": (39, "카페"), "P445": (12, "관광지"),
    "P446": (28, "레포츠"), "P447": (12, "관광지"), "P448": (12, "관광지"), "P449": (38, "시장"), "P450": (12, "산책"),
    "P451": (12, "관광지"), "P452": (12, "관광지"), "P453": (12, "관광지"), "P454": (14, "전시"), "P455": (12, "산책"),
    "P456": (39, "식당"), "P457": (12, "관광지"), "P458": (28, "레포츠"), "P459": (12, "관광지"), "P460": (12, "공원"),
    "P461": (38, "시장"), "P462": (39, "식당"), "P463": (28, "레포츠"), "P464": (14, "전시"), "P465": (39, "식당"),
    "P466": (12, "관광지"), "P467": (12, "관광지"), "P468": (12, "관광지"),
}

# ---- 영업시간 ---------------------------------------------------------------------------------
# 2026-12-19(토요일, 동절기) 하루 구간. 시트 "영업·관람시간" 원문을 그날 기준으로 직접 읽었다(규칙은 docs/iaynu/places-216.md 4절).
# "24H" = 상시 개방(00:00~23:59), None = 확인 불가. 기존 64곳과 겹치는 48곳은 build_places64.HOURS와 같다(원문이 같음을 아래에서 확인한다).
# 시설이 여럿인 원문은 맨 앞에 적힌 시설 기준이다(아래 주석에 시설을 적었다). 닫는 시각은 운영 종료이고 입장 마감이 아니다.
HOURS_NEW = {
    "P301": "24H", "P302": "09:00~18:00", "P303": None,              # 점포별 상이
    "P304": "09:30~17:00",                                           # 동절기(11~2월)
    "P305": None, "P306": "09:30~17:00",                             # 동절기(12~2월)
    "P307": "09:00~18:00", "P308": None,
    "P309": None, "P310": "10:00~22:00",                             # 시설별 상이(전화문의)
    "P311": "10:00~17:00",                                           # 동절기(10~6월)
    "P312": None, "P313": None,                                      # 시설별 상이(전화문의)
    "P314": "09:00~17:00",                                           # 11~2월
    "P315": "24H", "P316": "24H", "P317": "09:00~18:00", "P318": "24H", "P319": None, "P320": "09:00~18:00", "P321": None,
    "P322": "09:00~21:00", "P323": "09:00~17:30", "P324": "09:00~18:00", "P325": "24H", "P326": "09:00~18:00", "P327": "24H",
    "P328": "09:00~22:00",                                           # [포천아트밸리] 토요일(입장 마감 20:00)
    "P329": None, "P330": "09:00~18:00", "P331": "09:00~18:00",
    "P332": "10:00~22:00",                                           # 9/19~다음 해 6/13 토요일(입장 마감 21:00)
    "P333": "09:00~17:00",                                           # 11~2월
    "P334": "10:00~18:00",
    "P335": "09:00~17:00",                                           # 11~2월
    "P336": "10:00~17:00", "P337": None, "P338": "24H", "P339": "06:00~20:00", "P340": "24H",
    "P341": "09:00~17:30",                                           # 11~12월
    "P342": None, "P343": None,                                      # 점포별 상이 · 기상 변동으로 상이
    "P344": "24H", "P345": None, "P346": None,
    "P347": "09:00~17:30",                                           # 비수기(10~4월)
    "P348": "09:00~17:30",                                           # 동절기(11~4월)
    "P349": "09:30~17:30",
    "P350": "09:00~17:00",                                           # 11~2월
    "P351": None, "P352": "10:00~18:00", "P353": "24H", "P354": "09:00~17:00", "P355": "24H", "P356": None,
    "P357": "24H", "P358": "24H",
    "P359": "09:00~19:00",                                           # [해운대 해변열차] 동절기(스카이캡슐은 08:30~18:00)
    "P360": "04:30~20:30", "P361": "05:00~19:00", "P362": "24H", "P363": None, "P364": None, "P365": "24H",
    "P366": "03:30~20:00", "P367": "09:00~18:00", "P368": "09:00~17:00",
    "P369": "10:00~16:00",                                           # 11~2월(원문 그대로)
    "P370": "09:00~17:00",                                           # [휴양림] 동절기
    "P371": None, "P372": "24H", "P373": "24H", "P374": "09:30~17:30",
    "P375": "09:00~20:00",                                           # 동절기 금~일·공휴일
    "P376": "09:00~18:00", "P377": "09:30~17:30",
    "P378": "10:00~18:00",                                           # 11~2월
    "P379": "10:00~18:00",                                           # [아쿠아리움]
    "P380": "09:00~20:00",                                           # [전시](체험전시는 주말 10:00~19:00)
    "P381": "10:00~13:30,14:00~17:30",                               # 13:30~14:00 준비 시간
    "P382": "10:00~22:00", "P383": None, "P384": None,
    "P385": "10:00~19:00",                                           # [워터파크] 실내(찜질스파는 10:00~22:00)
    "P386": "10:00~22:00", "P387": None,                             # 시설별 상이(공연 일정)
    "P388": "09:00~18:00", "P389": None, "P390": None, "P391": None,
    "P392": "11:00~19:00", "P393": "10:00~18:00", "P394": "10:00~17:00", "P395": None, "P396": None,
    "P397": "09:00~18:00",
    "P398": "10:00~18:00",                                           # [아트센터]
    "P399": "09:00~17:00",                                           # 동절기(11~2월)
    "P400": "10:00~21:00",                                           # 점포별 상이함(원문에 시간이 하나 적힘)
    "P401": "10:30~21:00", "P402": None, "P403": "09:30~17:30", "P404": "10:00~18:00", "P405": None, "P406": "09:00~18:00",
    "P407": "10:00~17:30", "P408": "06:00~23:00",
    "P409": "09:00~22:00",                                           # 정문(후문·천마총은 21:30)
    "P410": None,                                                    # 점포별 상이
    "P411": "09:00~18:00",                                           # 동절기(11~2월) 단축 운영
    "P412": "24H",
    "P413": "09:00~17:00",                                           # 동절기(10~3월)
    "P414": "09:00~17:00",                                           # 동절기
    "P415": "09:30~18:00", "P416": "24H", "P417": None, "P418": None,
    "P419": "09:00~17:00", "P420": "09:00~17:00",                    # 동절기(11~2월)
    "P421": "09:00~17:00", "P422": "09:00~17:00",                    # 동절기(11~2월)
    "P423": "09:00~18:00", "P424": None, "P425": "24H", "P426": "10:00~17:30", "P427": "24H", "P428": "09:00~18:00",
    "P429": "24H",                                                   # [정림사지 5층석탑] 상시 개방(박물관은 동절기 09:00~17:00)
    "P430": "09:00~17:00",                                           # 동절기(11~2월)
    "P431": "09:00~17:00",                                           # [11~2월](야간 개장은 4~11월 1일)
    "P432": None, "P433": None, "P434": "24H", "P435": None, "P436": "24H", "P437": "24H",   # [하조대] 상시 개방
    "P438": "24H", "P439": None,
    "P440": "09:00~12:00,12:30~16:00",                               # 탑승 시간 09:00~16:00, 12:00~12:30 장비 점검
    "P441": None, "P442": "09:00~18:00", "P443": None, "P444": None,
    "P445": "09:00~18:00",                                           # 주말
    "P446": "10:00~20:30",
    "P447": "18:30~22:00",                                           # 동계(10~2월)
    "P448": "24H", "P449": "08:30~21:30", "P450": "24H",
    "P451": "10:00~22:00",                                           # 시즌별 상이(원문에 시간이 하나 적힘)
    "P452": "10:00~18:00",                                           # 주말 실내(실외는 11:00~17:00)
    "P453": "10:00~22:00",                                           # 금~일
    "P454": "10:00~18:00",
    "P455": "09:00~17:00",                                           # 동절기
    "P456": None,
    "P457": "10:30~20:00",                                           # 동절기
    "P458": None,
    "P459": "10:00~18:00",
    "P460": "09:00~17:00",                                           # 동절기(11~2월)
    "P461": None, "P462": None, "P463": None,
    "P464": "09:30~17:00",                                           # 11~2월
    "P465": None,
    "P466": "09:00~19:00",                                           # 12~2월 토요일
    "P467": "10:00~17:00",                                           # 운영일 변동
    "P468": None,
}

# 시트가 "확인 불가"가 아닌데 하나로 못 정해 null로 둔 곳(사유). 기존 64곳과 겹치는 곳의 null도 여기서 확인한다.
UNRESOLVED_NOTE = "시설·점포별로 달라 하나로 정할 수 없음(원문 참고)"


# ---- 사진 ---------------------------------------------------------------------------------------
def photo_verdict(row):
    """사진출처.csv 한 줄 → (올려도 되는가, 이유). 라이선스 이름(CC 버전 또는 퍼블릭 도메인)·작가·원본 URL·라이선스 URL이 모두 분명한 것만."""
    lic = (row.get("라이선스") or "").strip()
    author = (row.get("작가·기관·채널") or "").strip()
    src = (row.get("사진 원본 URL") or "").strip()
    lic_url = (row.get("라이선스 URL") or "").strip()
    if not (CC_RE.match(lic) or PD_RE.match(lic)):
        if lic == "재사용 조건 미확인":
            return False, "재사용 조건 미확인(%s)" % (author or "제공처 불명")
        if lic.startswith("유튜브 썸네일"):
            return False, "유튜브 썸네일, 별도 허락 미확인(%s)" % (author or "채널 불명")
        if lic == "미확인":
            return False, "출처 불명(%s)" % (author or "사용자 제공")
        return False, "라이선스 불분명(%s)" % (lic or "비어 있음")
    if not author or "작가 미상" in author or "채널" in author:
        return False, "작가 불분명(%s)" % (author or "비어 있음")
    if any(w in src.lower() for w in ("blog", "youtube", "youtu.be", "tistory")):
        return False, "블로그·영상 출처(%s)" % src
    if not src.startswith("https://"):
        return False, "원본 URL 없음"
    if not lic_url.startswith("https://"):
        return False, "라이선스 URL 없음"
    return True, ""


def blur_regions(raw, boxes):
    """원본 바이트의 지정한 영역(비율)을 알아볼 수 없게 흐린다. 모자이크 뒤 가우시안 흐림이라 글자가 복원되지 않는다. 무손실 PNG로 돌려준다."""
    from PIL import Image, ImageFilter, ImageOps

    im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
    w, h = im.size
    for l, t, r, b in boxes:
        box = (int(l * w), int(t * h), int(r * w) + 1, int(b * h) + 1)
        part = im.crop(box)
        pw, ph = part.size
        part = part.resize((max(1, pw // 12), max(1, ph // 8)), Image.BILINEAR).resize((pw, ph), Image.NEAREST)
        im.paste(part.filter(ImageFilter.GaussianBlur(4)), box)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def small_signature(raw):
    from PIL import Image, ImageOps

    im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("L").resize((24, 24))
    return list(im.getdata())


def same_photo(raw_a, raw_b):
    a, b = small_signature(raw_a), small_signature(raw_b)
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a) <= SAME_PHOTO_MAX_DIFF


# ---- 원본 읽기 ------------------------------------------------------------------------------------
class Source:
    """zip 파일 또는 풀어 둔 폴더에서 바이트를 읽는다. 읽기만 한다."""

    def __init__(self, path):
        self.path = Path(path)
        self.zip = zipfile.ZipFile(self.path) if self.path.is_file() else None

    def read(self, name):
        if self.zip is not None:
            return self.zip.read(name)
        return (self.path / name).read_bytes()

    def json(self, name):
        return json.loads(self.read(name).decode("utf-8-sig"))

    def csv(self, name):
        return list(csv.DictReader(io.StringIO(self.read(name).decode("utf-8-sig"))))


def blank(v):
    return None if v in ("", None) else v


def hours_basis(pid, shared, hours_value, status, hours_text):
    if status == "확인 불가":
        return "시트가 확인 불가로 적음"
    if hours_value is None:
        return UNRESOLVED_NOTE
    if shared:
        return "places64와 같은 값(원문이 같음). 원문을 %s(토) 기준으로 읽음" % DAY
    return "원문을 %s(토, 동절기) 기준으로 직접 읽음" % DAY


def tags_for(kind, category, indoor):
    """주제 엔진이 읽는 낱말. 시트 "유형"(kind)과 업종에서 작업자가 규칙으로 붙였다(시트에 없는 값) [확인 필요]."""
    tags = []
    if indoor is True:
        tags.append("실내")
    if category == "전시":
        tags.append("전시")
    if category in ("산책", "공원"):
        tags.append("산책")
    if "대나무" in kind:
        tags += ["대숲", "숲"]
    elif any(w in kind for w in ("숲", "수목원", "정원", "휴양림", "차밭")):
        tags.append("숲")
    if any(w in kind for w in ("강변", "호수", "저수지")):
        tags.append("강변 전망")
    if any(w in kind for w in ("유적", "궁궐", "성곽", "역사", "근대", "교량", "한옥", "왕릉", "서원", "사찰", "민속", "문화유산",
                               "석탑", "폐역", "누정", "성지")):
        tags += ["역사", "유적"]
    if any(w in kind for w in ("유적", "궁궐", "성곽", "왕릉", "서원", "석탑", "문화유산", "누정", "사찰", "민속마을")):
        tags.append("문화재")
    if category == "해변":
        tags += ["바다", "해변"]
    if any(w in kind for w in ("해안", "항구", "바다", "포구", "해변열차", "유람선", "서핑", "수상체험")):
        tags += ["바다", "해안"]
    out = []
    for t in tags:
        if t not in out:
            out.append(t)
    return out


# ---- 본체 ---------------------------------------------------------------------------------------
def build(source, places_dir, with_photos=True):
    src = Source(source)
    rows = src.json("LG_Mate_216.json")
    regions = src.json("regions.json")
    photo_rows = {r["DB 번호"]: r for r in src.csv("사진출처.csv")}

    ids = [r["DB 번호"] for r in rows]
    assert len(ids) == 216 and len(set(ids)) == 216, "장소 216곳·DB 번호 중복 없음"
    assert set(photo_rows) == set(ids), "사진출처.csv의 DB 번호가 장소와 다릅니다"
    assert len(regions) == 36 and [r["course_id"] for r in regions] == ["C%02d" % i for i in range(1, 37)]
    p64 = {p["place_id"]: p for p in json.loads(PLACES64.read_text(encoding="utf-8"))["places"]}
    demo16 = json.loads(DEMO16.read_text(encoding="utf-8"))
    shared = [i for i in ids if i in p64]
    assert set(TYPES_NEW) == set(ids) - set(p64), "유형 표가 새 168곳과 다릅니다"
    assert set(HOURS_NEW) == set(ids) - set(p64), "영업시간 표가 새 168곳과 다릅니다"
    assert Counter(r["출처 구분"] for r in rows) == {"신규": 168, "기존 64 연계": 28, "기본 20": 20}
    assert Counter(r["서비스 테마"] for r in rows) == {t: 36 for t in THEMES}
    assert Counter(r["영상 연결"] for r in rows) == {"시간 핀": 103, "장소 영상": 103, "지역 대표 영상": 10}

    by_course = defaultdict(list)
    for r in rows:
        by_course[r["코스 ID"]].append(r)
    by_id = {r["DB 번호"]: r for r in rows}
    courses = []
    for reg in regions:
        cid = reg["course_id"]
        group = by_course[cid]
        order = [reg["saved_id"]] + reg["recommendation_ids"]
        assert sorted(order) == sorted(g["DB 번호"] for g in group) and len(order) == 6, cid
        assert by_id[reg["saved_id"]]["역할"] == "찜" and all(by_id[i]["역할"] == "주변 추천" for i in reg["recommendation_ids"]), cid
        assert {g["지역"] for g in group} == {reg["region"]} and {g["서비스 테마"] for g in group} == {reg["theme"]}, cid
        assert [by_id[i]["지역 내 순번"] for i in order] == [1, 2, 3, 4, 5, 6], cid
        assert {g["대표 영상 URL"] for g in group} == {reg["video_url"]}, cid     # 지역 대표 영상은 지역 6곳이 모두 같다
        courses.append({
            "course_id": cid, "region": reg["region"], "theme": reg["theme"], "saved": reg["saved_id"],
            "nearby": reg["recommendation_ids"], "video": {"url": reg["video_url"], "start_s": reg["start_sec"]},
        })

    places, photo_report, uploads = [], [], []
    for r in rows:
        pid = r["DB 번호"]
        is_shared = pid in p64
        ctype, category = b64.TYPES[pid] if is_shared else TYPES_NEW[pid]
        if is_shared:
            assert (r["장소명"], r["주소"], r["영업·관람시간"]) == (p64[pid]["name"], p64[pid]["provenance"]["address"],
                                                              p64[pid]["provenance"]["hours_text"]), pid
            assert (r["위도"], r["경도"]) == (p64[pid]["location"]["lat"], p64[pid]["location"]["lng"]), pid
            code = b64.HOURS[pid]
        else:
            code = HOURS_NEW[pid]
        status = r["시간 확인"]
        if status == "확인 불가":
            code = None
        else:
            # 확인 불가가 아닌데 값이 없으면 사유가 있는 곳이다(점포·시설별 상이 등). 원문에 시간이 없는 곳은 따로 없다.
            assert code is not None or re.search(r"상이|전화|문의|기상", r["영업·관람시간"]) or is_shared, pid
        sheet_indoor = r["실내외"]
        indoor = True if sheet_indoor == "실내" else False if sheet_indoor == "실외" else None
        intervals = b64.parse_hours(code)
        ph = photo_rows[pid]
        ok, why = photo_verdict(ph)
        if pid in b64.PHOTO_HOLD:
            ok, why = False, b64.PHOTO_HOLD[pid]
        # 권리 확인 전 사진도 올린다(주인 결정 2026-12-20). 라이선스 칸은 CSV 값 그대로이고 확인된 것처럼 쓰지 않는다.
        face = FACE_HOLD.get(pid)
        unverified = (not ok) and face is None
        if face:
            pstatus, preason = "올리지 않음", "%s; %s, 주인 확인 전 보류" % (why, face)
        elif unverified:
            pstatus, preason = "올림(권리 확인 전, 시연용)", why
        else:
            pstatus, preason = "올림", None
        photo = {"file": None, "status": pstatus, "reason": preason,
                 "author": ph["작가·기관·채널"], "license": ph["라이선스"], "license_url": blank(ph["라이선스 URL"]),
                 "source_url": blank(ph["사진 원본 URL"])}
        if unverified:
            photo["unverified"] = True
        if pid in FACES_SHOWN:
            photo["people"] = FACES_SHOWN[pid] + " 얼굴 식별 가능"
        if pid in PHOTO_BLUR:
            photo["blurred"] = PHOTO_BLUR[pid]["what"]
        if pid in PHONE_VISIBLE:
            photo["phone_visible"] = PHONE_VISIBLE[pid]
        if pid in PHOTO_MARKS["blog"]:
            photo["mark"] = "블로그"
        elif pid in PHOTO_MARKS["other"]:
            photo["mark"] = PHOTO_MARKS["other"][pid]
        photo_report.append({"db_no": pid, "name": r["장소명"], "ok": ok, "unverified": unverified, "face_hold": face, "reason": why, "author": ph["작가·기관·채널"],
                             "license": ph["라이선스"], "license_url": blank(ph["라이선스 URL"]), "source_url": blank(ph["사진 원본 URL"]),
                             "sheet_path": ph["사진 경로"]})
        if (ok or unverified) and with_photos:
            raw = src.read(ph["사진 경로"])
            existing = places_dir / (pid + ".jpg")
            prior = None
            credits_path = places_dir / "credits.json"
            if credits_path.is_file():
                prior = json.loads(credits_path.read_text(encoding="utf-8"))["photos"].get(pid)
            if unverified and existing.is_file() and prior is not None and prior.get("set") == UNVERIFIED_SET:
                # 이 스크립트로 이미 올린 사진이면 다시 올리지 않는다(같은 입력으로 다시 돌려도 같은 결과).
                assert same_photo(raw, existing.read_bytes()), "%s: 올라간 사진과 다른 그림입니다" % pid
                photo.update({"file": pid + ".jpg"})
                photo_report[-1].update({"file": pid + ".jpg", "reused": True})
            elif existing.is_file() and prior is not None:
                # 이미 올라간 사진(#136)이면 같은 사진·같은 출처인지 확인만 하고 다시 올리지 않는다.
                assert same_photo(raw, existing.read_bytes()), "%s: 올라간 사진과 다른 그림입니다" % pid
                assert (prior["author"], prior["license"], prior["source_url"]) == (ph["작가·기관·채널"], ph["라이선스"], ph["사진 원본 URL"]), pid
                assert prior["license_url"].rstrip("/") == ph["라이선스 URL"].rstrip("/"), pid
                photo.update({"file": pid + ".jpg", "status": "올림(이미 올라간 사진 재사용)"})
                photo_report[-1].update({"file": pid + ".jpg", "reused": True})
            else:
                if pid in PHOTO_BLUR:
                    raw = blur_regions(raw, PHOTO_BLUR[pid]["boxes"])
                uploads.append((pid, raw, r["장소명"], ph, not unverified))
        provenance_photo_file = photo["file"]
        saved_row = by_id[r["찜 장소 ID"]]
        place = {
            "place_id": pid,
            "name": r["장소명"],
            "category": category,
            "location": {"lat": r["위도"], "lng": r["경도"]},
            "indoor": b64.fact(indoor),
            "hours": {"value": intervals, "source": "team_survey" if intervals is not None else "none", "fetched_at": RECORDED_AT},
            "tags": tags_for(r["유형"], category, indoor),
            "source_kind": "search",
            "provenance": {
                "provider": "시연 장소 표 LG_Mate_216.zip(LG_Mate_216.json, %s 조회, 운영 정보는 %s 기준으로 읽음)" % (SOURCE_DAY, DAY),
                "db_no": pid,
                "contenttypeid": str(ctype),
                "contenttype_basis": "시트에 유형 번호 없음. 작업자가 장소마다 고름 [확인 필요]",
                "address": r["주소"],
                "region": r["지역"],
                "course_id": r["코스 ID"],
                "service_theme": r["서비스 테마"],
                "region_order": r["지역 내 순번"],
                "role": r["역할"],
                "kind": r["유형"],
                "feature": r["장소 특징"],
                "coord_basis": r["좌표 기준"],
                "sheet_indoor": sheet_indoor,
                "sheet_hours_status": status,
                "hours_text": r["영업·관람시간"],
                "hours_basis": hours_basis(pid, is_shared, intervals, status, r["영업·관람시간"]),
                "hours_checked": "%s 조회. 방문 전 재확인이 필요하다" % SOURCE_DAY,
                "origin": r["출처 구분"],
                "selection": r["선정 구분"],
                "legacy_id": blank(r["기존 자료 ID"]),
                "legacy_name": blank(r["기존 장소명"]),
                "sheet_theme": r["추천 주제"],          # 옛 분류. 테마 필터에는 service_theme을 쓴다
                "legacy_theme": blank(r["기존 추천 주제"]),
                "saved_place": r["찜 장소 ID"],
                "photo_file": provenance_photo_file,
                "photo": photo,
                "ops": {
                    "notes": r["휴무와 유의사항"],
                    "source": {"text": r["시간·주소 자료"], "url": blank(r["시간·주소 URL"])},
                    "compare_url": blank(r["운영시간 비교 URL"]),
                    "position_source_url": blank(r["좌표 출처 URL"]),
                },
                "video": {
                    "link": r["영상 연결"],            # 시간 핀 / 장소 영상 / 지역 대표 영상
                    "kind": r["영상 구분"], "program": r["프로그램·채널"], "summary": r["장면 요약"], "basis": blank(r["장면 근거"]),
                    "pin_time": blank(r["핀 시각"]), "url": r["유튜브 URL"], "start_s": r["시작 초"], "title": r["영상 원제"],
                    "whole_url": r["영상 원본 URL"], "region_video_url": r["대표 영상 URL"],
                    "extra": {"url": blank(r["추가 유튜브 URL"]), "start_s": r["추가 시작 초"], "title": blank(r["추가 영상 원제"]),
                              "note": blank(r["추가 자료 설명"])},
                },
            },
        }
        assert saved_row["역할"] == "찜"
        places.append(place)

    # 지역 점: 지역마다 장소 6곳 평균 좌표
    home = demo16["points"]["home"]
    points = {"home": dict(home)}
    destinations = {}
    for cid, group in sorted(by_course.items()):
        points[cid] = {"lat": sum(g["위도"] for g in group) / 6, "lng": sum(g["경도"] for g in group) / 6}
        destinations[group[0]["지역"]] = cid
    assert len(destinations) == 36
    loc = {k: (v["lat"], v["lng"]) for k, v in points.items()}
    loc.update({p["place_id"]: (p["location"]["lat"], p["location"]["lng"]) for p in places})
    pairs = []
    for cid, group in sorted(by_course.items()):
        nodes = [cid] + [g["DB 번호"] for g in group]
        pairs += [(a, b) for a in nodes for b in nodes if a != b]
    for k in loc:
        if k != "home":
            pairs += [("home", k), (k, "home")]
    legs = {"%s>%s" % (a, b): b64.estimate_leg(loc[a], loc[b]) for a, b in pairs}

    fixture = {
        "note": "시연 장소 216곳(6개 서비스 테마 × 6개 지역 × 찜 1곳 + 추천 후보 5곳) 지역 파일. 시연 서버가 기본으로 읽지 않는다"
                "(TRAVEL_FIXTURE=places216.json으로만). 이름·주소·좌표·실내외·영업시간·영상·사진 출처는 시연 장소 표 LG_Mate_216.zip을 옮겼다. "
                "테마 필터는 서비스 테마(provenance.service_theme)를 쓴다. 영업시간은 day(2026-12-19, 토요일, 동절기) 하루 구간이며 "
                "방문 전 재확인이 필요하다. 시트가 시간을 못 적었거나 점포별로 다른 곳은 hours.value가 null(확인 불가)이다. "
                "이동 시간·거리는 추정값이다(legs_source). 출발·귀가는 demo16과 같은 점이고 시트에 없다. 자세한 내용은 docs/iaynu/places-216.md.",
        "recorded_at": RECORDED_AT,
        "day": DAY,
        "home": "home",
        "destinations": destinations,
        "saved": [c["saved"] for c in courses],
        "points": points,
        "home_name": demo16["home_name"],
        "home_address": demo16["home_address"],
        "service_themes": {t: [c["course_id"] for c in courses if c["theme"] == t] for t in THEMES},
        "courses": courses,
        "places": places,
        "legs": legs,
        "legs_source": "estimate",
        "legs_note": "직선거리 × 1.3, 도로 거리 앞 30km는 40km/h·그 뒤는 80km/h 추정. 지역 안(지역 점 + 6곳) 모든 방향, 집 ↔ 지역 점·모든 장소만 넣었다. "
                     "지역 사이 구간은 없다(없으면 엔진은 녹화되지 않은 구간으로 본다)",
        # 지역 사이 구간은 서버가 같은 추정식으로 채운다(travel/providers/fixture.py Legs). TRAVEL_LEGS_FALLBACK=off로 끈다
        "legs_fallback": "estimate",
        # 지역 우선 추천·먼 곳 안내·다음 날 귀가 문장(travel/region_first.py, 실사용 3단계)
        "region_first": True,
        "weather": [],
        "preloaded": [],
        "source": "LG_Mate_216.zip(LG_Mate_216.json, regions.json, 사진출처.csv). base/ 보관본(기존 20곳)은 216곳에 포함돼 읽지 않았다",
    }
    return fixture, photo_report, uploads, overlaps(rows, p64, demo16, by_id)


def hav_m(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


def overlaps(rows, p64, demo16, by_id):
    """기존 64곳·demo16과 DB 번호·이름 겹침, 216곳 안의 겹침 후보. 바꾸지 않고 보고만 한다."""
    out = {}
    ids = set(by_id)
    out["places64_shared"] = []
    for i in sorted(ids & set(p64)):
        r, p = by_id[i], p64[i]
        diff = {}
        if r["지역"] != p["provenance"]["region"]:
            diff["region"] = [p["provenance"]["region"], r["지역"]]
        if r["코스 ID"] != p["provenance"]["course_id"]:
            diff["course_id"] = [p["provenance"]["course_id"], r["코스 ID"]]
        if r["역할"] != p["provenance"]["role"]:
            diff["role"] = [p["provenance"]["role"], r["역할"]]
        if r["찜 장소 ID"] != p["provenance"]["saved_place"]:
            diff["saved_place"] = [p["provenance"]["saved_place"], r["찜 장소 ID"]]
        out["places64_shared"].append({"db_no": i, "name": r["장소명"], "diff": diff})
    out["places64_only"] = [{"db_no": i, "name": p64[i]["name"]} for i in sorted(set(p64) - ids)]
    out["demo16_same_name"] = []
    for r in rows:
        for p in demo16["places"]:
            if p["name"] == r["장소명"]:
                out["demo16_same_name"].append({
                    "db_no": r["DB 번호"], "demo16_id": p["place_id"], "name": r["장소명"],
                    "meters": round(hav_m((r["위도"], r["경도"]), (p["location"]["lat"], p["location"]["lng"]))),
                    "demo16_category": p["category"]})
    out["name_collisions_within_216"] = [n for n, c in Counter(r["장소명"] for r in rows).items() if c > 1]
    addr = defaultdict(list)
    for r in rows:
        addr[r["주소"]].append((r["DB 번호"], r["장소명"]))
    out["same_address"] = [v for v in addr.values() if len(v) > 1]
    near = []
    for n, a in enumerate(rows):
        for b in rows[n + 1:]:
            m = hav_m((a["위도"], a["경도"]), (b["위도"], b["경도"]))
            if m < 150:
                near.append((a["DB 번호"], a["장소명"], b["DB 번호"], b["장소명"], round(m)))
    out["within_150m"] = near
    out["name_contains"] = [(a["DB 번호"], a["장소명"], b["DB 번호"], b["장소명"]) for n, a in enumerate(rows) for b in rows[n + 1:]
                            if a["장소명"] in b["장소명"] or b["장소명"] in a["장소명"]]
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("source", help="LG_Mate_216.zip 또는 풀어 둔 폴더")
    ap.add_argument("--report", help="저장소 밖에 쓸 보고서 JSON(사진 판정, 기존 파일과의 겹침)")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 요약만 낸다")
    ap.add_argument("--places-dir", default=str(PLACES_DIR), help="사진·credits.json 폴더(기본: web/demo/assets/places)")
    args = ap.parse_args()
    try:
        import PIL  # noqa: F401
    except ImportError as exc:
        sys.exit("Pillow가 필요합니다(저장소 의존성에는 없음): %s" % exc)
    places_dir = Path(args.places_dir)
    fixture, photos, uploads, over = build(args.source, places_dir)

    done = []
    verified = {}
    for pid, raw, name, ph, ok_verified in uploads:
        data, size, quality = b64.shrink(raw)
        done.append((pid, data, name, ph))
        verified[pid] = ok_verified
        for item in photos:
            if item["db_no"] == pid:
                item.update({"file": pid + ".jpg", "bytes": len(data), "size": size, "quality": quality})
        for p in fixture["places"]:
            if p["place_id"] == pid:
                p["provenance"]["photo_file"] = pid + ".jpg"
                p["provenance"]["photo"]["file"] = pid + ".jpg"
    reused = sum(1 for x in photos if x.get("reused"))
    print("장소 %d, 사진: 이미 올라간 것 재사용 %d / 새로 올림 %d / 올리지 않음 %d" % (
        len(fixture["places"]), reused, len(done), len(photos) - reused - len(done)))
    print("권리 확인 전 사진(%s): %d장, 보류 %d장: %s, 흐림 처리: %s" % (
        UNVERIFIED_SET, sum(1 for x in photos if x["unverified"]), len(FACE_HOLD), ", ".join(sorted(FACE_HOLD)) or "-", ", ".join(sorted(PHOTO_BLUR))))
    print("영업시간 null %d곳, 지역 %d, legs %d" % (sum(1 for p in fixture["places"] if p["hours"]["value"] is None),
                                              len(fixture["destinations"]), len(fixture["legs"])))
    if args.report:
        Path(args.report).write_text(json.dumps({"photos": photos, "overlaps": over}, ensure_ascii=False, indent=1), encoding="utf-8")
    if args.dry_run:
        return

    places_dir.mkdir(parents=True, exist_ok=True)
    credits_path = places_dir / "credits.json"
    if done:
        credits = json.loads(credits_path.read_text(encoding="utf-8"))
        for pid, data, name, ph in done:
            (places_dir / (pid + ".jpg")).write_bytes(data)
            row = {
                "file": pid + ".jpg", "name": name, "db_no": pid, "set": "places216",
                "author": ph["작가·기관·채널"], "license": ph["라이선스"], "license_url": ph["라이선스 URL"],
                "source_url": ph["사진 원본 URL"],
                "modified": "화면용으로 축소·재압축(긴 변 %dpx 이하, JPEG, 메타데이터 제거)" % b64.MAX_SIDE,
            }
            if not verified[pid]:
                # CSV 값을 그대로 적는다. 라이선스가 있는 것처럼 쓰지 않는다(license 칸은 "재사용 조건 미확인" 등 CSV 값).
                row.update({"set": UNVERIFIED_SET, "image_url": ph["이미지 직접 URL"], "usage_terms": ph["이용 조건"],
                            "retrieved": ph["조회일"], "verified": False})
                decorate_unverified_row(row, pid)
                if pid in PHOTO_BLUR:
                    row["modified"] += "; %s를 흐리게 처리" % PHOTO_BLUR[pid]["what"]
            credits["photos"][pid] = row
        credits_path.write_text(json.dumps(credits, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if credits_path.is_file():
        # 이미 올라간 권리 확인 전 줄도 같은 규칙으로 note·표시 칸을 다시 맞춘다(규칙을 바꾼 뒤 다시 돌려도 같은 결과).
        credits = json.loads(credits_path.read_text(encoding="utf-8"))
        before = json.dumps(credits, ensure_ascii=False)
        for pid, row in credits["photos"].items():
            if row.get("set") == UNVERIFIED_SET:
                decorate_unverified_row(row, pid)
        if json.dumps(credits, ensure_ascii=False) != before:
            credits_path.write_text(json.dumps(credits, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    FIXTURE.write_text(json.dumps(fixture, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("썼다:", FIXTURE.relative_to(REPO), ", 새 사진", len(done), "장")


if __name__ == "__main__":
    main()
