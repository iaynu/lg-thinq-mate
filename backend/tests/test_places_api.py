"""GET /v1/places/nearby 계약. 카카오와 관광공사 값은 모두 지어낸 예시입니다."""
from datetime import date, datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers import Providers, TourPlace, TourRegion, budget

LAT, LNG = 37.5, 127.5
STEP = 0.001  # 위도 0.001도는 약 111m


def doc(place_id, name, group, north=0.0):
    return {"id": place_id, "place_name": name, "category_group_name": group, "road_address_name": f"경기 양평군 {name}로",
            "x": str(LNG), "y": str(LAT + north)}


KAKAO = {"AT4": [doc("10", "예시정원", "관광명소", STEP)], "CT1": [], "CE7": [doc("20", "예시카페", "카페")],
         "FD6": [doc("30", "예시식당", "음식점")]}


def tour(content_id, name, kind, north=0.0, **changes):
    return TourPlace(**{"content_id": content_id, "name": name, "kind": kind, "address": "경기도 양평군 예시로 1", "lat": LAT + north,
                        "lng": LNG, "modified_at": date(2026, 1, 2), **changes})


@pytest.fixture
def call(tmp_path):
    """call(주소 뒤의 값, 실패시킬 카카오 분류, 접속 주소, 설정) → 응답."""
    settings = {"_env_file": None, "providers_mode": "auto", "kakao_rest_api_key": "kakao-test", "tour_places_path": tmp_path / "tour.json"}
    Providers(Settings(**settings)).save_tour_region(TourRegion(
        region="경기도 양평군", loaded_at=datetime(2026, 12, 14, tzinfo=timezone.utc), total=6, places=[
            tour("1", "예시정원", "attraction", STEP, link="linked", place_id="10", image_url="https://img/1.jpg", image_license="Type3"),
            tour("2", "예시카페", "food", link="linked", place_id="20", image_url="https://img/2.jpg", image_license="Type1"),
            tour("3", "관광공사에만", "attraction", 3 * STEP, link="none"),
            tour("4", "예시정원마을", "attraction", 2 * STEP, link="unsure", maybe_place_ids=["10"]),
            tour("5", "예시레저", "leports", link="none"), tour("6", "먼곳", "attraction", 0.1, link="none")]))
    calls = []

    def send(query, *, broken=(), host="127.0.0.1", **changes):
        def upstream(request):
            group = request.url.params["category_group_code"]
            calls.append(group)
            return httpx.Response(500) if group in broken else httpx.Response(200, json={"documents": KAKAO[group]})
        app = create_app(Settings(**settings | changes), transport=httpx.MockTransport(upstream))
        with TestClient(app, client=(host, 50505)) as client:
            return client.get(f"/v1/places/nearby?lat={LAT}&lng={LNG}{query}")
    budget.reset()
    send.calls = calls
    yield send
    budget.reset()


def test_two_sources_become_one_list_by_distance_without_duplicates(call):
    response = call("")
    body = response.json()
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    assert [(place["id"], place["map_check"], place["sources"]) for place in body["places"]] == [
        ("kakao:10", "on_map", ["kakao", "visitkorea"]), ("tour:4", "unsure", ["visitkorea"]), ("tour:3", "not_found", ["visitkorea"])]
    first, second, third = body["places"]
    assert first["distance_m"] == 111 and first["category"] == "관광명소" and first["address"] == "경기 양평군 예시정원로"
    assert first["photo"] == {"url": "https://img/1.jpg", "license": "Type3", "editable": False, "credit": "출처: 한국관광공사"}
    assert second["maybe_same"] == ["10"] and second["place_id"] is None and third["photo"] is None
    assert (body["kakao"], body["failed_kinds"], body["tour_regions"][0]["region"]) == ("live", [], "경기도 양평군")


def test_kinds_are_unified_even_when_the_two_services_disagree(call):
    cafe = call("&kind=cafe").json()["places"]  # 관광공사는 카페를 음식점으로 분류합니다.
    assert [(place["id"], place["kind"], place["tour_content_id"], place["photo"]["editable"]) for place in cafe] == [("kakao:20", "cafe", "2", True)]
    both = call("&kind=food&kind=cafe&kind=food").json()["places"]
    assert sorted((place["id"], place["kind"]) for place in both) == [("kakao:20", "cafe"), ("kakao:30", "food")]
    call.calls.clear()
    assert [place["id"] for place in call("&kind=leports").json()["places"]] == ["tour:5"] and call.calls == []


def test_missing_kakao_answers_are_reported_not_hidden(call):
    body = call("&kind=attraction&kind=food", broken=("AT4",)).json()
    assert body["failed_kinds"] == ["attraction"]
    assert {"kakao:30", "kakao:10", "tour:3"} <= {place["id"] for place in body["places"]}  # 관광공사에 이어 둔 ID는 남음
    assert call("", kakao_rest_api_key="").json()["kakao"] == "fixture"


def test_bad_requests_remote_callers_and_broken_files_are_refused(call, tmp_path):
    for query in ("&radius_m=20001", "&radius_m=0", "&kind=hotel", "&lat=100"):
        assert call(query).status_code == 422, query
    assert call("", host="10.0.0.5").status_code == 403 and call.calls == []
    (tmp_path / "tour.json").write_text("{", encoding="utf-8")
    assert call("").status_code == 500
