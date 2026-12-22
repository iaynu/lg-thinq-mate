"""주행 화면 장소표(web/demo/visits.json)가 시연 지역 파일과 맞는지."""
import json

import pytest

from scripts import build_ride_visits as R
from travel.providers.fixture import load_fixture


def test_committed_table_is_current():
    assert R.main(["--check"]) == 0, "server/ 에서 python -m scripts.build_ride_visits 를 다시 실행하세요"


@pytest.mark.parametrize("name", ["demo16.json", "demo16-spec.json", "places216.json"])
def test_every_demo_place_is_known_to_the_ride_screen(name):
    visits = json.loads(R.VISITS.read_text(encoding="utf-8"))
    assert [p["name"] for p in load_fixture(name)["places"] if p["place_id"] not in visits] == []
