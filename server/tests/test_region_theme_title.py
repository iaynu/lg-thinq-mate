"""주제 제목 지역화(216곳 지역 파일, travel/region_first.py THEME_TITLES, 주인 결정 2026-12-21).

엔진 묶음 제목에는 경주 시연 시절의 지역 이름이 박혀 있다("당일치기 여행으로 경주는 어때요?", "…, 동해안은 어때요?").
지역 우선 지역 파일에서만 이 두 제목을 고른 지역 이름으로, 고른 지역이 없으면 지역 없는 문구로 바꾼다.
묶음은 목적지가 없을 때(둘러보기)만 나오므로 출발 지역만 고른 여행(start)과 지역 질문을 건너뛴 여행에서 보인다.
표시가 없는 지역 파일(시연 기본·spec·demo16)은 제목이 그대로다(대본 04 "당일치기 여행으로 경주는 어때요?").
"""

import json

import pytest
from fastapi.testclient import TestClient

from app import main
from scripts import enumerate_pregen_texts as enumerate_texts
from test_ask_questions import press
from test_destination_voice import Voice, waiting
from test_mvp_demo import new_id
from travel import region_first
from travel.engine import policy
from travel.providers import fixture

PLACES216 = "places216.json"
TITLE = {t.key: t.title for t in policy.THEMES}


def raw():
    return json.loads((fixture.FIXTURE_DIR / PLACES216).read_text(encoding="utf-8"))


def key_of(name):
    return raw()["destinations"][name]


@pytest.fixture
def places216(monkeypatch):
    monkeypatch.setenv("TRAVEL_FIXTURE", PLACES216)


@pytest.fixture
def http(monkeypatch, places216):
    monkeypatch.delenv("TRAVEL_LEGS_FALLBACK", raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", "2026-12-19T10:00+09:00")
    main.state.clear()
    with TestClient(main.app) as client:
        yield client


@pytest.mark.parametrize("name, title", [
    ("경주", "당일치기 여행으로 경주는 어때요?"),
    ("양평", "당일치기 여행으로 양평은 어때요?"),
    ("강화도", "당일치기 여행으로 강화도는 어때요?"),
])
def test_day_title_takes_the_chosen_region(places216, name, title):
    assert region_first.theme_title(TITLE["day"], key_of(name)) == title


def test_sea_title_takes_the_chosen_region_and_plain_titles_without_one(places216):
    assert region_first.theme_title(TITLE["sea"], key_of("여수")) == "바다가 보고 싶은 오늘, 여수 바다는 어때요?"
    assert region_first.theme_title(TITLE["day"], None) == "당일치기 여행은 어때요?"
    assert region_first.theme_title(TITLE["sea"], None) == "바다가 보고 싶은 오늘, 바닷가는 어때요?"


def test_other_titles_and_unknown_values_stay(places216):
    for key in ("rain", "rest"):
        assert region_first.theme_title(TITLE[key], key_of("경주")) == TITLE[key]
    assert region_first.theme_title(None, key_of("경주")) is None
    assert region_first.theme_title("다른 제목", None) == "다른 제목"


@pytest.mark.parametrize("name", ["demo16.json", "demo16-spec.json", "gyeongju.json"])
def test_titles_are_unchanged_without_the_region_flag(monkeypatch, name):
    monkeypatch.setenv("TRAVEL_FIXTURE", name)
    for title in TITLE.values():
        assert region_first.theme_title(title, None) == title


def test_every_changed_title_is_in_the_enumerated_list():
    names = list(region_first.parse(PLACES216, raw()).names)
    titles = region_first.all_theme_titles(names)
    assert len(titles) == 2 * (len(names) + 1)
    assert set(titles) <= set(enumerate_texts.theme_titles(["places216.json"]))
    listed = set((fixture.FIXTURE_DIR.parents[1] / "tts" / "pregen_texts_all.txt").read_text(encoding="utf-8").splitlines())
    assert set(titles) <= listed


@pytest.mark.pipeline
def test_skipping_the_region_speaks_the_plain_day_title(http):
    voice = Voice(http)
    voice.start()
    press(voice, "none", waiting(voice).question_id)
    press(voice, "solo", waiting(voice).question_id)
    press(voice, "food", waiting(voice).question_id)  # 맛집 → day 묶음이 맨 앞(policy.theme_lead)
    reply = press(voice, "18:00", waiting(voice).question_id)
    assert (reply.template_id, reply.text) == ("rec.theme", "당일치기 여행은 어때요?")
    listed = voice.post("/v1/trips/%s/recommend" % voice.trip_id, base_version=voice.ledger()["version"])
    themes = {c["theme"] for c in listed["candidates"]}
    assert TITLE["day"] not in themes and TITLE["sea"] not in themes


def test_a_trip_started_from_a_region_shows_that_region_in_the_title(http):
    made = http.post("/v1/trips", json={"session_id": new_id("tt-s"), "request_id": new_id("tt-r"), "start": "경주"})
    assert made.status_code == 200, made.text
    trip = made.json()
    listed = http.post("/v1/trips/%s/recommend" % trip["id"], json={
        "request_id": new_id("tt-r"), "base_version": trip["condition_version"]}).json()
    themes = [c["theme"] for c in listed["candidates"]]
    assert "당일치기 여행으로 경주는 어때요?" in themes, themes
    assert all("동해안" not in (t or "") for t in themes)
