"""216곳 시연 공식 장면 A·B(TRAVEL_DEMO_SCENARIO=places216, 시계 2026-12-19 10:30 멈춤)를 화면이 부르는 순서대로 돈다.

화면(web/demo/travel.js)의 호출 순서를 그대로 따른다.
- 검색 카드 [담기](addFromSearch): 여행이 없으면 POST /v1/trips(start=카드 지역) → POST destination(query=카드 지역)
  → POST recommend(include_place_ids=고른 곳). 화면은 고른 곳을 선택해 둔다(selectAfterSearch).
- [한 화면에서 조건 고르기](openPlan): 출발 지역 없이 여행을 연다(집 = 태화강역) → 조건 저장(PATCH conditions).
- [코스 확인하기](makeCourse): POST /v1/itineraries. [승인하고 출발](decide): POST decision. [출발]: POST depart.

장면 A: 제천에서 시작하는 당일 코스(케이블카 + 제천 곳 하나). 장면 B: 집에서 양양 서피비치(먼 곳 안내, 다음 날 귀가, 승인 안 함).
이 파일에서 서버가 읽어 준 글은 tts/pregen_texts_places216.txt에 모두 있어야 한다(scripts/make_places216_pregen_texts.py가
이 파일을 돌려 목록을 만든다). 이동 시간은 추정(직선 × 1.3, 앞 30km 40km/h·그 뒤 80km/h)이라 숫자를 여기서 고정한다.
"""

import os

import pytest
from fastapi.testclient import TestClient

from app import main, scenario
from test_mvp_demo import new_id

KEYS = ("TRAVEL_FIXTURE", "TRAVEL_SIM_START", "TRAVEL_SIM_FREEZE", "TRAVEL_DEMO_VIA", "TRAVEL_DEMO_FLOW",
        "TRAVEL_LEGS_FALLBACK", "TTS_PREGEN_DIR", "TTS_PREGEN_TEXTS")
CABLE = "청풍호반케이블카"
SURFY = "서피비치"
A_OTHERS = ("카페너른", "청풍문화유산단지", "능강솟대문화공간")  # A3에서 케이블카 뒤에 나오는 제천 후보(A4에서 하나 더 고른다)
FAR = "이동이 길어 귀가가 늦어질 수 있어요."


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    """lifespan(scenario.apply)은 os.environ에 직접 채운다. 처음 값을 저장했다가 끝날 때 되돌린다(test_places216_profile과 같다)."""
    keys = (scenario.ENV, *KEYS)
    saved = {key: os.environ.get(key) for key in keys}
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv(scenario.ENV, "places216")
    main.state.clear()
    yield
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


@pytest.fixture(autouse=True)
def every_spoken_sentence_is_listed(clean):
    """이 파일의 시험마다 서버가 읽어 준 글(이벤트·REST 응답의 reply·announce)을 문장으로 잘라, 고정 문장이 아닌 것이
    tts/pregen_texts_places216.txt에 모두 있는지 본다. 빠졌으면 python scripts/make_places216_pregen_texts.py로 다시 만든다."""
    from scripts import make_places216_pregen_texts as listed

    with listed.listening(listed.SCENARIO) as heard:
        yield heard
    if os.environ.get(listed.COLLECTING_ENV):
        return  # 목록을 새로 만드는 중
    missing = [x for x in listed.dynamic_sentences(heard) if x not in set(listed.read_list())]
    assert not missing, "미리 만들 소리 목록에 없는 문장(scripts/make_places216_pregen_texts.py로 다시 만든다): %s" % missing


@pytest.fixture
def http():
    with TestClient(main.app) as client:
        yield client


class Screen:
    """화면 한 장(세션 하나)이 부르는 순서 그대로."""

    def __init__(self, http):
        self.http, self.session, self.trip, self.ledger, self.list = http, new_id("s216"), None, None, None
        self.searched_region = None

    def post(self, path, body):
        done = self.http.post(path, json={"request_id": new_id("r216"), **body})
        assert done.status_code == 200, done.text
        return done.json()

    @property
    def url(self):
        return "/v1/trips/%s/" % self.trip

    def ensure_trip(self, start=None):
        if self.trip:
            return
        body = {"session_id": self.session} if start is None else {"session_id": self.session, "start": start}
        made = self.post("/v1/trips", body)
        self.trip, self.ledger = made["id"], made["condition_version"]

    def search(self, q):
        return self.http.get("/v1/places/search", params={"q": q, "limit": 20}).json()["hits"]

    def add_from_search(self, hit):
        """검색 카드 [담기]."""
        region = hit["place"]["region"]
        self.ensure_trip(region)
        if region != self.searched_region:
            said = self.post(self.url + "destination", {"base_version": self.ledger, "query": region})
            self.ledger = said["ledger"]["version"]
            if said["status"] == "set":
                self.searched_region = region
        self.list = self.post(self.url + "recommend", {"base_version": self.ledger,
                                                       "include_place_ids": [hit["place_id"]]})
        return self.list

    def save_return_by(self, value):
        done = self.http.patch(self.url + "conditions", json={
            "request_id": new_id("r216"), "base_version": self.ledger, "remove": [],
            "set": [{"key": "return_by", "value": value, "scope": "trip", "source": "touch"}]})
        assert done.status_code == 200, done.text
        self.ledger = done.json()["version"]

    def save_plan(self, return_by):
        """조건 한 화면 [저장]: PATCH conditions 뒤 추천을 다시 부른다(savePlan)."""
        self.save_return_by(return_by)
        self.list = self.post(self.url + "recommend", {"base_version": self.ledger})
        return self.list

    def end(self):
        """[여행 끝내기]: POST end → 회고(TripSummary). 화면은 홈으로 돌아가 다음 여행을 새로 연다."""
        summary = self.post(self.url + "end", {})
        self.trip, self.ledger, self.list, self.searched_region = None, None, None, None
        return summary

    def make_course(self, names):
        ids = [next(c["id"] for c in self.list["candidates"] if c["place"]["name"] == n) for n in names]
        return self.post("/v1/itineraries", {"trip_id": self.trip, "candidate_ids": ids,
                                             "list_version": self.list["list_version"]})["proposal"]

    def decide(self, proposal, decision):
        return self.post("/v1/proposals/%s/decision" % proposal["id"],
                         {"base_version": proposal["base_version"], "decision": decision, "input_mode": "touch"})

    def depart(self, itinerary_version):
        return self.post(self.url + "depart", {"base_version": itinerary_version})


def hit(screen, q, name):
    hits = screen.search(q)
    assert len(hits) == 6 and all(h["place"]["region"] == q for h in hits)
    return next(h for h in hits if h["place"]["name"] == name)


def names(listed):
    return [c["place"]["name"] for c in listed["candidates"]]


def return_evidence(proposal):
    return [v["evidence"] for v in proposal["violations"] if v["key"] == "return_by"]


@pytest.mark.pipeline
@pytest.mark.parametrize("second", (None,) + A_OTHERS)
def test_scene_a_jecheon_day_course(http, second):
    """A1 검색 "제천" → A2 케이블카 [담기](여행 시작, 출발·목적지 제천) → A3 케이블카 1번, 제천 곳만 → A4 하나 더(또는 그대로)
    → A5 코스 초안(당일 귀가, 위반 없음) → A6 승인 → 출발."""
    screen = Screen(http)
    listed = screen.add_from_search(hit(screen, "제천", CABLE))
    assert screen.searched_region == "제천"
    assert names(listed)[0] == CABLE and set(names(listed)[1:]) == set(A_OTHERS)
    assert all(c["place"]["region"] == "제천" and not c.get("notice") for c in listed["candidates"])
    proposal = screen.make_course([CABLE] + ([second] if second else []))
    assert proposal["status"] == "open" and proposal["violations"] == []
    approved = screen.decide(proposal, "approve")
    assert approved["itinerary"]["status"] == "confirmed"
    trip = screen.depart(approved["itinerary"]["version"])
    assert trip["progress"]


def test_scene_a_reads_a_same_day_return(http, every_spoken_sentence_is_listed):
    """A5에서 읽는 귀가 시각: 케이블카만이면 낮 12시 24분, 카페너른을 더하면 오후 1시 24분(당일)."""
    screen = Screen(http)
    screen.add_from_search(hit(screen, "제천", CABLE))
    assert screen.make_course([CABLE])["proposed"]["return_eta"] == "2026-12-19T12:24:10+09:00"
    assert screen.make_course([CABLE, "카페너른"])["proposed"]["return_eta"].startswith("2026-12-19T13:24")
    spoken = " ".join(every_spoken_sentence_is_listed)
    assert "지금 코스로는 낮 12시 24분에 돌아와요." in spoken and "지금 코스로는 오후 1시 24분에 돌아와요." in spoken


@pytest.mark.pipeline
@pytest.mark.parametrize("second", (None, "인구해수욕장"))
def test_scene_b_far_course_from_home(http, second, every_spoken_sentence_is_listed):
    """B1 출발 지역 없이 시작(집 = 태화강역), 귀가 18:00 → B2 검색 "양양" → 서피비치 [담기] → B3 모든 후보에 먼 곳 안내
    → B4 코스 초안의 귀가 판정: 서피비치만이면 22:25(당일), 인구해수욕장을 더하면 "다음 날 00:03"
    → B5 승인하지 않고 거절(확정 코스 없음)."""
    screen = Screen(http)
    screen.ensure_trip()
    screen.save_return_by("18:00")
    listed = screen.add_from_search(hit(screen, "양양", SURFY))
    assert screen.searched_region == "양양" and names(listed)[0] == SURFY
    assert all(c["place"]["region"] == "양양" and c["notice"] == FAR for c in listed["candidates"])
    proposal = screen.make_course([SURFY] + ([second] if second else []))
    assert proposal["status"] == "open"
    evidence = return_evidence(proposal)
    assert len(evidence) == 1 and "귀가 조건 18:00" in evidence[0]
    spoken = " ".join(every_spoken_sentence_is_listed)
    if second is None:
        assert evidence[0].startswith("예상 귀가 22:25,") and "지금 코스로는 오후 10시 25분에 돌아와요." in spoken
    else:
        assert evidence[0].startswith("예상 귀가 다음 날 00:03,") and "지금 코스로는 밤 12시 3분에 돌아와요." in spoken
    rejected = screen.decide(proposal, "reject")
    assert rejected["proposal"]["status"] == "rejected"
    assert rejected.get("itinerary") is None



@pytest.mark.pipeline
def test_official_order_in_one_tab(http, every_spoken_sentence_is_listed):
    """공식 장면 순서(216곳 탭 하나, 약 3분): A(케이블카 + 카페너른, 승인·출발) → [여행 끝내기] → B(조건 화면 귀가 18:00,
    서피비치 + 인구해수욕장, 다음 날 00:03, 거절). A를 끝내지 않으면 B가 A의 여행(출발 제천)을 이어 써서 숫자가 달라진다."""
    screen = Screen(http)
    screen.add_from_search(hit(screen, "제천", CABLE))
    proposal = screen.make_course([CABLE, "카페너른"])
    assert proposal["proposed"]["return_eta"].startswith("2026-12-19T13:24") and proposal["violations"] == []
    approved = screen.decide(proposal, "approve")
    screen.depart(approved["itinerary"]["version"])
    summary = screen.end()
    assert summary["trip"]["status"] == "ended"

    screen.ensure_trip()
    screen.save_plan("18:00")
    listed = screen.add_from_search(hit(screen, "양양", SURFY))
    assert names(listed)[0] == SURFY and all(c["notice"] == FAR for c in listed["candidates"])
    proposal = screen.make_course([SURFY, "인구해수욕장"])
    assert return_evidence(proposal)[0].startswith("예상 귀가 다음 날 00:03,")
    assert screen.decide(proposal, "reject")["proposal"]["status"] == "rejected"
    spoken = " ".join(every_spoken_sentence_is_listed)
    assert "지금 코스로는 오후 1시 24분에 돌아와요." in spoken and "지금 코스로는 밤 12시 3분에 돌아와요." in spoken
