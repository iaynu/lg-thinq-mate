"""PlaceSummary.address·region(계약 1.6.8, 선택 칸): 장소 파일의 provenance에서 채우고 없으면 비운다."""
import pytest

import schemas as s
from travel import bridge
from travel.engine.schemas import PlaceInfo
from travel.providers.fixture import FixtureProviders


def info(**extra):
    return PlaceInfo(place_id="P1", name="월정교", category="문화유적", **extra)


def test_summary_without_provenance_leaves_both_empty():
    summary = bridge._summary(info())
    assert summary.address is None and summary.region is None


def test_region_from_file_wins_and_address_is_copied():
    summary = bridge._summary(info(provenance={"address": "경상북도 경주시 교동 274", "region": "경주 시내"}))
    assert (summary.address, summary.region) == ("경상북도 경주시 교동 274", "경주 시내")


@pytest.mark.parametrize("address,region", [
    ("경상북도 경주시 교동 274", "경주"),
    ("강원특별자치도 양양군 현남면 1", "양양"),
    ("경기도 양평군 양서면 3", "양평"),
    ("서울특별시 종로구 세종로 1", None),
    ("부산광역시 해운대구 우동 1", None),
    ("경기도 시흥시 정왕동 1", "시흥"),   # 시·군이 없으면 비운다
    ("", None),
])
def test_region_is_taken_from_address_when_file_has_none(address, region):
    summary = bridge._summary(info(provenance={"address": address}))
    assert summary.region == region


def test_blank_provenance_values_are_ignored():
    place = info(provenance={"address": "  ", "region": ""})
    assert place.address is None and place.region is None


def test_provenance_other_keys_are_not_read():
    place = info(provenance={"provider": "x", "service_theme": "y"})
    assert place.address is None and place.region is None


@pytest.mark.parametrize("name", ["places216.json", "demo16.json"])
def test_fixture_places_carry_address_and_summary_region(name):
    places = FixtureProviders(name).places
    assert places
    with_address = [p for p in places if p.address]
    assert with_address, name
    summaries = [bridge._summary(p) for p in with_address]
    assert all(x.address for x in summaries)
    assert any(x.region for x in summaries)
    if name == "places216.json":
        assert all(p.region for p in places)   # 216곳 모두 지역 이름이 파일에 있다


def test_places216_gyeongju_region_exists():
    names = {bridge._summary(p).region for p in FixtureProviders("places216.json").places}
    assert "경주" in names


def test_contract_fields_are_optional_and_listed():
    props = s.PlaceSummary.model_json_schema()["properties"]
    assert "address" in props and "region" in props
    assert "address" not in s.PlaceSummary.model_json_schema().get("required", [])
    assert s.PlaceSummary(name="x", data_source="team").model_dump(exclude_none=True) == {"name": "x", "data_source": "team"}
