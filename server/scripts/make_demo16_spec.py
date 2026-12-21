"""명세(시연 영상 S1~S15) 지역 파일 travel/fixtures/demo16-spec.json을 demo16.json에서 만든다. 개발 A, 명세 서버 1차.

python scripts/make_demo16_spec.py          # 파일을 다시 쓴다
python scripts/make_demo16_spec.py --check  # 지금 파일이 이 스크립트 결과와 같은지만 본다(다르면 종료 코드 1)

demo16.json은 건드리지 않는다(확정 대본 회귀). 바꾸는 것:
1. 장소 "보문호반길"(카페 거리, 가상 시연 장소)를 더하고 다른 지점과의 구간을 demo16.json과 같은 추정식
   (직선거리 × 1.3 ÷ 40km/h)으로 채운다.
2. 명세 숫자에 맞춘 구간(방향별): 집(태화강역) → 여미온 46분(S4·S7 11:16 도착), 집 → 대릉원 47분, 집 → 월정교 47.5분
   (명세 S4 카드 46분 근처. 여미온과 같은 46분이면 월정교부터가 동률로 첫 방문지가 될 수 있어 1~1.5분 차이를 둔다),
   여미온·대릉원·월정교 → 집 80분
   (경주에서 돌아오는 저녁 길, S10), 여미온·대릉원·월정교 → 보문호반길 10분, 보문호반길 → 집 80분
   (S7에서 [빠른 순서 적용하기] 없이 승인해 마지막 방문지가 여미온이나 대릉원이어도 16:00 장면이 17:20·17:55·18:15).
   경주의 다른 시연 장소 6곳(GYEONGJU_MORE: 첨성대·동궁과 월지·국립경주박물관·경북천년숲정원·보문호·불국사)도
   → 집 80분, → 보문호반길 10분이다(코스에 넣어 마지막 방문지가 되어도 16:00 장면이 17:20·17:55·18:15). 가는 방향은 그대로. 돌아오는 구간이 같으므로
   여미온 → 대릉원 → 월정교가 가장 빠른 순서이고(경주 안 이동이 가장 짧다) 마지막 방문지가 월정교다(16:00 정차 장면). 16:00 월정교에서 바로 귀가 17:20, 카페(체류 20 + 대기 5) 17:55, 대기 25분이면 18:15가 엔진 계산으로 나온다.
3. 선택 칸: demo_dwell_min(명세 스토리보드의 머무는 분), demo_wait_min(카페 대기 5), demo_rain(S8 비 시간대),
   search_catalog(장소 검색·담기 전용 보조 카탈로그 places216.json, 216곳 전체 시연 ①).
4. 찜은 월정교 하나(명세: 영상 힌트 월정교, 나머지는 추천에서 담는다).
숫자는 입력일 뿐이고 도착·귀가 예정은 엔진이 계산한다(통합 규칙 4).
"""

import json
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))

from travel.engine.conditions import haversine_m  # noqa: E402
from travel.engine.schemas import GeoPoint  # noqa: E402

FIXTURES = SERVER / "travel" / "fixtures"
SOURCE, TARGET = FIXTURES / "demo16.json", FIXTURES / "demo16-spec.json"

HOME = "home"
WOLJEONG = "tour-2603509"  # 월정교
DAEREUNG = "tour-1492402"  # 대릉원
YEOMION = "tour-2904241"   # 여미온 황리단길점
# 경주의 다른 시연 장소(추천에 나올 수 있다). 코스에 넣어도 16:00 장면의 귀가·카페 시각이 같게 나오도록
# 돌아오는 구간(→ 태화강역 80분)과 카페 구간(→ 보문호반길 10분)만 맞춘다. 가는 방향(태화강역 → 이곳)은
# 추천 목록이 바뀌므로 건드리지 않는다(발표 전 안정화 2026-12-17).
GYEONGJU_MORE = {
    "tour-126207": "첨성대",
    "tour-128526": "동궁과 월지",
    "tour-129778": "국립경주박물관",
    "tour-3032505": "경북천년숲정원",
    "tour-126134": "보문호",
    "tour-126166": "불국사",
}
CAFE = "spec-bomun-lakeside"
CAFE_PLACE = {
    "place_id": CAFE,
    "name": "보문호반길",
    "category": "카페",
    "location": {"lat": 35.8562, "lng": 129.2781},
    "indoor": {"value": True, "source": "team_survey", "fetched_at": "2026-12-17T00:00:00+09:00"},
    "hours": {"value": [{"open": "2026-12-19T09:00:00+09:00", "close": "2026-12-19T22:00:00+09:00"}],
              "source": "team_survey", "fetched_at": "2026-12-17T00:00:00+09:00"},
    "tags": ["카페", "호수", "휴식"],
    "source_kind": "search",
    "provenance": {"provider": "명세 시연용 가상 장소(보문호 북쪽 호숫가 카페 거리). 실제 상호가 아니다",
                   "simulated": True, "address": "경상북도 경주시 신평동 보문호 북쪽 호숫가(시연용)"},
}
SPEC_LEGS_S = {  # 방향별, 초. 명세 S4·S7(10:30 출발 → 여미온 11:16)과 S10~S12(주인 결정 2026-12-17)
    HOME + ">" + YEOMION: 46 * 60,
    HOME + ">" + DAEREUNG: 47 * 60,   # 여미온보다 1분, 월정교는 1.5분 길게: 동률이면 월정교가 첫 방문지가 된다
    HOME + ">" + WOLJEONG: 47 * 60 + 30,
    YEOMION + ">" + HOME: 80 * 60,   # 경주 → 태화강역은 저녁 귀갓길(S10 80분)으로 본다: 코스 세 곳 모두 같게
    DAEREUNG + ">" + HOME: 80 * 60,
    WOLJEONG + ">" + HOME: 80 * 60,
    YEOMION + ">" + CAFE: 10 * 60,  # 세 곳 어느 순서로 확정해도(마지막 방문지가 어디든) 카페 17:55·18:15
    DAEREUNG + ">" + CAFE: 10 * 60,
    WOLJEONG + ">" + CAFE: 10 * 60,
    CAFE + ">" + HOME: 80 * 60,
}
for _place in GYEONGJU_MORE:
    SPEC_LEGS_S[_place + ">" + HOME] = 80 * 60
    SPEC_LEGS_S[_place + ">" + CAFE] = 10 * 60
DWELL_MIN = {YEOMION: 55, DAEREUNG: 45, WOLJEONG: 35, CAFE: 20}  # 명세 스토리보드(UI.html) 값, 카페는 체류 20
WAIT_MIN = {CAFE: 5}  # S11 대기 5분(대기 변동 25분은 2차의 rest 주입)
RAIN = [{"start": "11:00", "end": "15:00", "prob": 80}]  # S8 "오후 3시쯤 그쳐요"
SAVED = [WOLJEONG]


def minutes(seconds: int) -> str:
    return str(seconds // 60) if seconds % 60 == 0 else "{:g}".format(seconds / 60)


def estimate(a: GeoPoint, b: GeoPoint) -> dict:
    meters = round(haversine_m(a, b) * 1.3)
    return {"s": round(meters / (40 / 3.6)), "m": meters}


SEARCH_CATALOG = "places216.json"
# 이름은 달라도 spec 장소와 같은 곳(보조 id → spec id). 검색·담기에서 빼고 spec 쪽만 낸다(담으면 추정 구간이라 대본 숫자가
# 달라진다, Fable 검토 #157). P409 경주 대릉원 일원 = 대릉원(약 400m)
SEARCH_CATALOG_SAME = {"P409": "tour-1492402"}


def build() -> dict:
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    data["note"] = ("명세(시연 영상 S1~S15) 지역 파일. demo16.json(시연 장소 16곳)에 카페 거리 보문호반길(가상 시연 장소)을 "
                    "더하고, 명세 숫자에 맞춘 구간(태화강역 → 여미온 46분·대릉원 47분·월정교 47.5분, 여미온·대릉원·월정교 → 태화강역 80분, 여미온·대릉원·월정교 → 보문호반길 10분, 보문호반길 → 태화강역 80분, "
                    "경주의 다른 시연 장소 6곳 → 태화강역 80분·보문호반길 10분)과 "
                    "선택 칸(demo_dwell_min·demo_wait_min·demo_rain)을 넣었다. scripts/make_demo16_spec.py가 만든다. "
                    "이동 시간·거리는 추정값이고 위 구간은 시연 값이다(simulated). docs/iaynu/spec-align.md")
    data["recorded_at"] = "2026-12-17T00:00:00+09:00"
    data["saved"] = SAVED
    data["places"] = data["places"] + [CAFE_PLACE]
    points = {k: GeoPoint(**v) for k, v in data["points"].items()}
    points.update({p["place_id"]: GeoPoint(**p["location"]) for p in data["places"]})
    legs = dict(data["legs"])
    for key in points:
        if key != CAFE:
            legs[key + ">" + CAFE] = estimate(points[key], points[CAFE])
            legs[CAFE + ">" + key] = estimate(points[CAFE], points[key])
    for key, seconds in SPEC_LEGS_S.items():
        legs[key] = {**legs[key], "s": seconds}
    data["legs"] = legs
    data["legs_note"] = (data["legs_note"] + ". 시연 값(명세 S4·S7·S10~S12): "
                         + ", ".join("{} {}분".format(k, minutes(s)) for k, s in SPEC_LEGS_S.items()))
    data["demo_dwell_min"] = DWELL_MIN
    data["demo_wait_min"] = WAIT_MIN
    data["demo_rain"] = RAIN
    # 216곳 전체 시연 ①: 장소 검색·검색으로 고른 곳 담기만 216곳 전체에서(추천 후보·숫자는 이 파일 그대로)
    data["search_catalog"] = SEARCH_CATALOG
    data["search_catalog_same"] = SEARCH_CATALOG_SAME
    data["source"] = data["source"] + " + 명세 시연 값(scripts/make_demo16_spec.py)"
    return data


def render(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def main(argv) -> int:
    text = render(build())
    if "--check" in argv:
        same = TARGET.is_file() and TARGET.read_text(encoding="utf-8") == text
        print("같음" if same else "다름: python scripts/make_demo16_spec.py로 다시 만드세요")
        return 0 if same else 1
    with open(TARGET, "w", encoding="utf-8", newline="\n") as f:  # 3.9 write_text에는 newline이 없다
        f.write(text)
    print("썼다:", TARGET)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
