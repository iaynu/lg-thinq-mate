"""관광공사 장소 적재와 카카오 장소 잇기. 응답 모양은 공공데이터포털 명세를 따랐고, 장소와 좌표는 모두 지어낸 예시입니다."""
import asyncio
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.providers import (Area, PlaceHit, ProviderError, ProviderUnavailable, Providers, TourPlace, TourRegion, budget)
from app.travel.tour import link, merge

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
from load_tour import apply, carry_links, link_all, review  # noqa: E402
from app.content_csv import read_csv  # noqa: E402
from app.travel.tour_review import ANSWER, LINK, NOTE  # noqa: E402

LAT, LNG = 37.5, 127.5
NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)
KEY = "abc+/=="


@pytest.fixture(autouse=True)
def fresh_budget():
    budget.reset()
    yield
    budget.reset()


def settings(tmp_path, **changes) -> Settings:
    return Settings(**{"_env_file": None, "visitkorea_api_key": KEY, "kakao_rest_api_key": "kakao-test",
                       "tour_places_path": tmp_path / "tour.json", **changes})


def spot(name="예시정원", content_id="1", lat=LAT, **changes) -> TourPlace:
    return TourPlace(**{"content_id": content_id, "name": name, "kind": "attraction", "lat": lat, "lng": LNG,
                        "modified_at": date(2026, 1, 2), **changes})


def hit(place_id, name, lat=LAT, category="관광명소") -> PlaceHit:
    return PlaceHit(place_id=place_id, name=name, category=category, lat=lat, lng=LNG, provider="kakao", fetched_at=NOW)


def row(content_id, title="예시정원", **changes) -> dict:
    return {"contentid": content_id, "contenttypeid": "12", "title": title, "addr1": "경기도 양평군 예시로 1", "addr2": "",
            "mapx": str(LNG), "mapy": str(LAT), "firstimage": "", "cpyrhtDivCd": "", "modifiedtime": "20260102030405", **changes}


def reply(items, total=None) -> httpx.Response:
    return httpx.Response(200, json={"response": {"header": {"resultCode": "0000", "resultMsg": "OK"}, "body": {
        "items": {"item": items} if items else "", "numOfRows": 100, "pageNo": 1, "totalCount": len(items) if total is None else total}}})


def tourism(pages, total=None, seen=None):
    """시·도 코드 → 시·군·구 코드 → 장소 목록 순서로 답하는 모의 관광공사."""
    def upstream(request):
        if seen is not None:
            seen.append(request)
        if request.url.path.endswith("ldongCode2"):
            return reply([{"code": "830", "name": "양평군"}] if "lDongRegnCd" in request.url.params else [{"code": "41", "name": "경기도"}])
        page = int(request.url.params["pageNo"]) - 1
        return reply(pages[page] if page < len(pages) else [], sum(map(len, pages)) if total is None else total)
    return upstream


def fetch(config, upstream, sigungu="양평군") -> TourRegion:
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            return await Providers(config, client).fetch_tour_region("경기도", sigungu)
    return asyncio.run(go())


def test_region_is_read_to_the_last_page_by_its_legal_code(tmp_path):
    seen, pages = [], [[row(str(number)) for number in range(100)], [row("100", "마지막")]]
    region = fetch(settings(tmp_path), tourism(pages, seen=seen))
    assert (region.region, region.total, len(region.places)) == ("경기도 양평군", 101, 101)
    assert len(seen) == 4 and {seen[-1].url.params[name] for name in ("lDongRegnCd", "lDongSignguCd")} == {"41", "830"}
    assert seen[0].url.params["serviceKey"] == KEY
    assert region.places[0].modified_at == date(2026, 1, 2) and region.places[0].link == "unchecked"


def test_both_key_shapes_from_the_portal_work(tmp_path):
    seen = []
    fetch(settings(tmp_path, visitkorea_api_key="abc%2B%2F%3D%3D"), tourism([[row("1")]], seen=seen))
    assert seen[0].url.params["serviceKey"] == KEY


def test_unusable_rows_are_left_out_and_pictures_need_a_known_licence(tmp_path):
    rows = [row("1", firstimage="http://tong.visitkorea.or.kr/1.jpg", cpyrhtDivCd="Type3"), row("2", firstimage="http://img/2.jpg"),
            row("축제", contenttypeid="15"), row("숙박", contenttypeid="32"), row("좌표없음", mapx="0", mapy="0"), row("빈좌표", mapx="")]
    region = fetch(settings(tmp_path), tourism([rows]))
    assert region.total == 6
    assert [(place.content_id, place.image_url, place.image_license) for place in region.places] == [
        ("1", "https://tong.visitkorea.or.kr/1.jpg", "Type3"), ("2", "", "")]


def test_partial_or_refused_answers_are_errors_and_never_show_the_key(tmp_path, caplog):
    config = settings(tmp_path)
    with pytest.raises(ProviderError, match="전체 5건 중 1건"):
        fetch(config, tourism([[row("1")]], total=5))
    with pytest.raises(ProviderError, match="가평군"):
        fetch(config, tourism([[row("1")]]), sigungu="가평군")
    refused = {"OpenAPI_ServiceResponse": {"cmmMsgHeader": {"errMsg": "SERVICE_KEY_IS_NOT_REGISTERED_ERROR", "returnReasonCode": "30"}}}
    with pytest.raises(ProviderError, match="NOT_REGISTERED") as caught:
        fetch(config, lambda request: httpx.Response(401, json=refused))
    with pytest.raises(ProviderError) as broken:
        fetch(config, lambda request: httpx.Response(500, json={}))
    assert "abc" not in f"{caught.value}{broken.value}{caplog.text}" and broken.value.__suppress_context__
    with pytest.raises(ProviderUnavailable):
        fetch(settings(tmp_path, visitkorea_api_key=""), tourism([[row("1")]]))


def test_only_the_same_name_within_500m_is_linked():
    nearby_shops = [hit("p", "예시정원 주차장", category="주차장"), hit("h", "예시정원핫도그", category="음식점")]
    linked = link(spot("예시정원(양평)"), [*nearby_shops, hit("k", "예시 정원")])
    assert (linked.link, linked.place_id, linked.maybe_place_ids) == ("linked", "k", [])
    only_similar = link(spot(), nearby_shops)
    assert (only_similar.link, only_similar.place_id, only_similar.maybe_place_ids) == ("unsure", None, ["h"])
    assert link(spot(), [hit("far", "예시정원", lat=LAT + 0.01)]).link == "unsure"          # 같은 이름이지만 약 1.1km
    assert link(spot(), [hit("a", "예시정원"), hit("b", "예시정원")]).maybe_place_ids == ["a", "b"]  # 어느 쪽인지 모름
    assert link(spot(), [hit("other", "다른곳", lat=LAT + 0.002), hit("away", "예시정원", lat=LAT + 1)]).link == "none"


def test_local_prefix_and_main_branch_marks_do_not_hide_the_same_place():
    here = {"address": "경기도 양평군 예시로 1"}
    for mine, theirs in (("양평 예시마을", "예시마을"), ("꽃예시", "양평꽃예시"), ("예시식당", "예시식당 본점"), ("예시관", "예시관 양평점")):
        assert link(spot(mine, **here), [hit("k", theirs)]).link == "linked", (mine, theirs)
    for mine, theirs in (("양평시장", "시장"), ("예시식당", "예시식당 2호점"), ("예시식당", "예시식당 별관")):
        assert link(spot(mine, **here), [hit("k", theirs)]).link == "unsure", (mine, theirs)
    assert link(spot("양평 예시마을"), [hit("k", "예시마을")]).link == "unsure"  # 주소를 모르면 지역 이름도 떼지 않음
    both = link(spot("양평 예시마을", **here), [hit("plain", "예시마을"), hit("full", "양평 예시마을")])
    assert both.place_id == "full"  # 그대로 같은 이름이 먼저
    assert link(spot("예시야영장"), [hit("k", "예시캠핑장"), hit("far", "예시캠핑장", lat=LAT + 0.002)]).maybe_place_ids == ["k"]


def test_merge_shows_one_place_once_and_flags_possible_duplicates():
    tour = [spot(content_id="1", link="linked", place_id="k"), spot(content_id="1b", link="linked", place_id="k"),
            spot("새정원", "2"), spot("관광공사에만", "3", link="none"), spot("예시", "4", link="unsure", maybe_place_ids=["k"]),
            spot("주변검색에는없음", "5", link="linked", place_id="z")]
    spots = merge([hit("k", "예시정원"), hit("n", "새정원"), hit("only", "카카오에만"), hit("k", "예시정원")], tour)
    assert [(item.place_id, item.tour and item.tour.content_id, item.sources) for item in spots] == [
        ("k", "1", ["kakao", "visitkorea"]), ("n", "2", ["kakao", "visitkorea"]), ("only", None, ["kakao"]),
        (None, "3", ["visitkorea"]), (None, "4", ["visitkorea"]), ("z", "5", ["visitkorea"])]
    assert spots[4].maybe_same == ["k"]


def test_saved_places_are_read_by_area_and_kind_without_any_call(tmp_path):
    config = settings(tmp_path)
    assert Providers(config).tour(Area(lat=LAT, lng=LNG)) == []
    region = TourRegion(region="경기도 양평군", loaded_at=NOW, total=3, places=[
        spot("먼곳", "1", lat=LAT + 0.02), spot("가까운곳", "2"), spot("박물관", "3", kind="culture"), spot("범위밖", "4", lat=LAT + 0.5)])
    Providers(config).save_tour_region(region)
    Providers(config).save_tour_region(region.model_copy(update={"region": "경기도 가평군", "places": []}))
    providers = Providers(config)
    assert [item.region for item in providers.tour_regions()] == ["경기도 양평군", "경기도 가평군"]
    assert [place.name for place in providers.tour(Area(lat=LAT, lng=LNG), "attraction")] == ["가까운곳", "먼곳"]
    assert len(providers.tour(Area(lat=LAT, lng=LNG))) == 3


def test_reload_keeps_links_of_unchanged_places_only():
    old = TourRegion(region="r", loaded_at=NOW, total=3, places=[
        spot("그대로", "1", link="linked", place_id="k1"), spot("옛이름", "2", link="linked", place_id="k2"), spot("없어짐", "3")])
    new = old.model_copy(update={"places": [spot("그대로", "1"), spot("새이름", "2"), spot("처음", "4")]})
    region, counts = carry_links(old, new)
    assert [(place.link, place.place_id) for place in region.places] == [("linked", "k1"), ("unchecked", None), ("unchecked", None)]
    assert counts == {"added": 1, "changed": 1, "removed": 1}


def test_linking_saves_progress_stores_only_ids_and_continues_later(tmp_path):
    config, calls = settings(tmp_path, providers_mode="live"), []

    def kakao(request):
        calls.append(request.url.params["query"])
        if len(calls) == 2:
            return httpx.Response(500)
        return httpx.Response(200, json={"documents": [{"id": f"k{len(calls)}", "place_name": request.url.params["query"],
                                                        "road_address_name": "카카오주소", "x": str(LNG), "y": str(LAT)}]})

    async def run(**options):
        async with httpx.AsyncClient(transport=httpx.MockTransport(kakao)) as client:
            await link_all(Providers(config, client), pause=0, **options)

    Providers(config).save_tour_region(TourRegion(region="r", loaded_at=NOW, total=2, places=[spot("하나", "1"), spot("둘", "2")]))
    with pytest.raises(ProviderError):
        asyncio.run(run())
    assert [place.link for place in Providers(config).tour_regions()[0].places] == ["linked", "unchecked"]
    asyncio.run(run())
    assert calls == ["하나", "둘", "둘"]
    assert [place.place_id for place in Providers(config).tour_regions()[0].places] == ["k1", "k3"]
    assert "카카오주소" not in (tmp_path / "tour.json").read_text(encoding="utf-8")
    Providers(config).save_tour_region(TourRegion(region="r", loaded_at=NOW, total=2, places=[
        spot("하나", "1", link="linked", place_id="k1"), spot("둘", "2", link="none")]))
    asyncio.run(run())
    assert len(calls) == 3  # 이미 대조한 곳은 다시 부르지 않음
    asyncio.run(run(retry=True))
    assert calls[3:] == ["둘"] and Providers(config).tour_regions()[0].places[1].link == "linked"


def test_people_decide_unsure_places_in_a_sheet_and_the_answers_stay(tmp_path, capsys):
    config, path = settings(tmp_path, providers_mode="live"), tmp_path / "review.csv"
    unsure = {"link": "unsure", "address": "경기도 양평군, 예시로 1"}
    region = TourRegion(region="r", loaded_at=NOW, total=7, places=[
        spot("같음", "1", maybe_place_ids=["11", "12"], **unsure), spot("다름", "2", maybe_place_ids=["21"], **unsure),
        spot("일부만", "3", maybe_place_ids=["31", "32"], **unsure), spot("둘다O", "4", maybe_place_ids=["41", "42"], **unsure),
        spot("오타", "5", maybe_place_ids=["51"], **unsure), spot("안적음", "6", maybe_place_ids=["61"], **unsure),
        spot("이미이음", "7", link="linked", place_id="71")])
    Providers(config).save_tour_region(region)
    review(Providers(config), path)

    def fill(answers):  # 엑셀처럼 수식은 주소로 바꾸고 CP949로 저장합니다.
        frame, _ = read_csv(path)
        assert len(frame) == 9 and "71" not in "".join(frame[LINK])
        frame[LINK] = frame[LINK].str.extract(r'"(.+)"', expand=False).fillna(frame[LINK])
        for place_id, answer in answers.items():
            frame.loc[frame[LINK].str.endswith(f"/{place_id}"), [ANSWER, NOTE]] = [answer, f"메모{place_id}"]
        frame.to_csv(path, index=False, encoding="cp949")

    fill({"11": "o", "12": "X", "21": "x", "31": "ㅌ", "41": "O", "42": "O", "51": "맞음"})
    apply(Providers(config), path)
    places = Providers(config).tour_regions()[0].places
    assert [(place.link, place.place_id, place.maybe_place_ids, place.reviewed) for place in places] == [
        ("linked", "11", [], True), ("none", None, [], True), ("unsure", None, ["32"], False),
        ("unsure", None, ["41", "42"], False), ("unsure", None, ["51"], False), ("unsure", None, ["61"], False),
        ("linked", "71", [], False)]
    said = capsys.readouterr().out
    assert "3곳에 반영" in said and "둘다O: O가 2개" in said and "오타: '맞음'" in said

    review(Providers(config), path)  # 다시 만들어도 적어 둔 답은 남고 끝난 줄만 빠짐
    frame, _ = read_csv(path)
    assert list(frame[NOTE]) == ["", "메모41", "메모42", "메모51", ""] and list(frame[ANSWER])[1:4] == ["O", "O", "맞음"]
    fresh = region.model_copy(update={"places": [place.model_copy(update={"link": "unchecked", "place_id": None, "maybe_place_ids": []})
                                                 for place in region.places]})
    again, _ = carry_links(Providers(config).tour_regions()[0], fresh)
    assert [place.reviewed for place in again.places][:2] == [True, True] and again.places[0].place_id == "11"
