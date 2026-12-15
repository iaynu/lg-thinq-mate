"""찜한 곳의 실제 우회 시간. 길찾기와 지도 응답은 모두 모의 응답입니다."""
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from app.providers import Point, ProviderError, Providers, ProviderUnavailable
from app.providers import budget as budgets
from test_content_db import kakao_row, live_upstream, settings_for
from test_wishlist import Session, act

NAVI = "apis-navi.kakaomobility.com"
# 이름: (위도, 경도, 경유했을 때의 [앞 구간, 뒤 구간] 초). 직행은 2000초입니다.
PLACES = {
    "두물머리": (37.5337, 127.3172, None), "송파구청": (37.5145, 127.1059, None),
    "세미원": (37.5397, 127.3256, [300, 1890]), "강변카페": (37.55, 127.28, [600, 1640]),
    "산속식물원": (37.60, 127.35, [1500, 2600]), "대전빵집": (36.33, 127.43, [9000, 9000]),
}


@pytest.fixture(autouse=True)
def clean_budget():
    budgets.reset()
    yield
    budgets.reset()


@pytest.fixture
def settings(tmp_path):
    return settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key")


def seed(settings, *wishes):
    """서버를 켜기 전에 찜 파일을 만들어 둡니다. (이름, 종류) 순서입니다."""
    path = Path(settings.gilmok_wishlist_path)
    rows = [{"key": f"kakao:{index}", "id": name, "category": category, "saved_by": "가족", "saved_at": "2026-12-14T00:00:00+00:00",
             "source": "https://www.youtube.com/watch?v=abcdefghijk", "video_title": "영상", "name": name, "branch": False,
             "place": {"id": name, "area": "", "category": category, "verification_status": "verified", "scenes": [],
                       "place_id": str(list(PLACES).index(name))}} for index, (name, category) in enumerate(wishes)]
    path.write_text(json.dumps({"version": 1, "places": rows}, ensure_ascii=False), encoding="utf-8")


def document(name):
    lat, lng, _ = PLACES[name]
    return kakao_row(str(list(PLACES).index(name)), name) | {"x": str(lng), "y": str(lat)}


def upstream(request, broken=lambda via: False):
    if request.url.host == NAVI:
        via = request.url.params.get("waypoints")
        if broken(via):
            return httpx.Response(200, json={"routes": [{"result_code": 101, "result_msg": "경유지 도로 탐색 실패"}]})
        legs = [2000] if not via else next(legs for lat, lng, legs in PLACES.values() if f"{lng},{lat}" == via)
        return httpx.Response(200, json={"routes": [{"result_code": 0, "summary": {"duration": sum(legs), "distance": 1000},
                                                     "sections": [{"duration": leg, "distance": 500} for leg in legs]}]})
    if request.url.host == "dapi.kakao.com":
        if request.url.path.endswith("address.json"):
            return httpx.Response(200, json={"documents": []})
        return httpx.Response(200, json={"documents": [document(name) for name in PLACES if name in request.url.params["query"]]})
    return live_upstream(request)


def navi_calls(room):
    return [call for call in room.calls if call.url.host == NAVI]


def drive_to_return(room):
    for scene in ("outbound", "return"):
        assert act(room, "presenter", kind="scene", scene=scene).status_code == 200
    return vehicle(room)


def vehicle(room):
    return room.client.get(room.path, headers={"Authorization": f'Bearer {room.tokens["presenter"]}'}).json()


def rows(state):
    return {row["name"]: row for row in state["comparison"]}


def test_saved_places_are_compared_with_measured_detours(settings):
    seed(settings, ("세미원", "정원"), ("강변카페", "디저트 카페"), ("산속식물원", "식물원"), ("대전빵집", "베이커리"), ("두물머리", "관광지"))
    with Session(settings, upstream) as room:
        assert not navi_calls(room)  # 보관함을 여는 것만으로는 길찾기를 부르지 않음
        state = drive_to_return(room)
        found = rows(state)
        # 2240초 - 2000초 = 4분. 카페는 기본 체류 시간(5~12분)이 있어 바로 비교합니다.
        cafe = found["강변카페"]
        assert (cafe["detour_min"], cafe["detour_source"], cafe["eta"], cafe["verdict"]) == (4, "kakao", [17 * 60 + 15, 17 * 60 + 22], "chosen")
        # 3분 10초는 올려서 4분. 정원은 기본 체류 시간이 없어 사용자가 정해야 합니다.
        garden = found["세미원"]
        assert (garden["detour_min"], garden["verdict"]) == (4, "dwell_needed") and "eta" not in garden
        assert (found["산속식물원"]["detour_min"], found["산속식물원"]["verdict"]) == (35, "detour_exceeded")
        # 멀리 있거나 출발지와 같은 곳은 부르지 않고 이유를 남깁니다.
        assert found["대전빵집"]["verdict"] == "unavailable" and "km" in found["대전빵집"]["reason"]
        assert found["두물머리"]["reason"] == "귀갓길 출발지와 같은 곳이에요."
        assert found["젤라또 카페"]["detour_source"] == "scenario" and found["젤라또 카페"]["detour_min"] == 9
        assert len(navi_calls(room)) == 4  # 직행 1회와 가까운 세 곳
        assert state["route_basis"] | {"measured_at": ""} == {"origin": "두물머리", "home": "송파구청", "direct_min": 33, "measured_at": ""}
        assert state["proposal"]["candidate"]["name"] == "강변카페"

        picked = act(room, "passenger", kind="dwell_choice", item_id="세미원", minutes=10).json()["state"]
        assert (rows(picked)["세미원"]["eta"], rows(picked)["세미원"]["verdict"]) == ([17 * 60 + 20] * 2, "chosen")
        assert len(navi_calls(room)) == 4


def test_visit_uses_the_measured_legs_and_the_wish_survives_the_round(settings):
    seed(settings, ("강변카페", "카페"))
    with Session(settings, upstream) as room:
        offer = drive_to_return(room)["proposal"]
        act(room, "driver", kind="decision", offer_id=offer["id"], version=offer["version"], decision="accept")
        act(room, "presenter", kind="scene", scene="visit")
        state = vehicle(room)
        visit = state["visit"]
        # 시연 귀갓길 33분 + 우회 4분 = 37분을 실제 구간 비율(600:1640)로 나누면 10분 + 27분입니다.
        assert visit["onward_min"] == 27 and visit["arrived_at"] == state["clock"]["minute"] == 16 * 60 + 43
        assert visit["eta"] == visit["planned_departure"] + 27 == 17 * 60 + 19
        act(room, "presenter", kind="scene", scene="extend")
        assert vehicle(room)["clock"]["minute"] == 16 * 60 + 51
        act(room, "presenter", kind="reset")
        wish = next(item for item in vehicle(room)["items"] if item.get("video_place"))
        assert wish["status"] == "pending" and vehicle(room)["route_basis"] is None


def test_route_failure_is_reported_and_only_the_failed_place_is_retried(settings):
    seed(settings, ("세미원", "정원"), ("강변카페", "카페"))
    down = {"on": True}

    def flaky(request):
        return upstream(request, broken=lambda via: down["on"] and via and via.startswith("127.28"))

    with Session(settings, flaky) as room:
        found = rows(drive_to_return(room))
        assert (found["강변카페"]["verdict"], found["강변카페"]["reason"]) == ("unavailable", "길찾기에서 우회 시간을 받지 못했어요.")
        assert "detour_min" not in found["강변카페"] and found["세미원"]["detour_min"] == 4
        down["on"] = False
        before = len(navi_calls(room))
        act(room, "presenter", kind="vehicle", stopped=False)
        assert rows(vehicle(room))["강변카페"]["detour_min"] == 4
        assert len(navi_calls(room)) == before + 2  # 직행과 실패했던 한 곳만


def test_no_detour_is_invented_without_a_basis_or_budget(tmp_path):
    for changes, reason in (({"gilmok_home": "없는동네"}, "귀갓길의 출발지나 집 위치를 지도에서 확인하지 못했어요."),
                            ({"providers_kakao_navi_daily_limit": 1}, "길찾기 호출 한도를 넘어 우회 시간을 구하지 못했어요.")):
        settings = settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key", **changes)
        seed(settings, ("세미원", "정원"))
        with Session(settings, upstream) as room:
            row = rows(drive_to_return(room))["세미원"]
            assert (row["verdict"], row["reason"]) == ("unavailable", reason) and "detour_min" not in row


def test_custom_home_is_not_shown(tmp_path):
    settings = settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key", gilmok_home="강변카페")
    seed(settings, ("세미원", "정원"))
    with Session(settings, upstream) as room:
        assert drive_to_return(room)["route_basis"]["home"] == "설정한 집"


def test_route_provider_needs_a_key_and_never_returns_a_guess(tmp_path):
    a, b = Point(lat=37.5, lng=127.3), Point(lat=37.6, lng=127.1)

    async def ask(response, **changes):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: response)) as client:
            return await Providers(settings_for(tmp_path, **changes), client).route(a, b)

    with pytest.raises(ProviderUnavailable):
        asyncio.run(ask(httpx.Response(200, json={})))
    for response in (httpx.Response(500), httpx.Response(200, json={"routes": []}), httpx.Response(200, json={"routes": [{"result_code": 103}]})):
        with pytest.raises(ProviderError):
            asyncio.run(ask(response, kakao_rest_api_key="key"))
