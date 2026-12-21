"""화면 지도(web/demo/map.js)의 216곳 좌표 표가 places216.json에서 만든 것과 같다(다시 만들 일이 있으면 이 시험이 알린다)."""

from scripts import build_map_places216 as build


def test_the_map_table_is_built_from_the_fixture():
    text = build.MAP_JS.read_bytes().decode("utf-8").replace("\r\n", "\n")
    assert build.render(text) == text


def test_every_fixture_place_has_a_row():
    assert len(build.rows()) == 216
