"""승인 전 안내(1.6 advisories)는 날씨를 읽으므로 반영 잠금 밖(엔진 단계)에서 만든다. 실제 날씨 API를 붙이기 전 정리.

코스 초안을 여는 네 길(말 코스·말 고치기·버튼 코스 POST /v1/itineraries·버튼 고치기 revise)이 모두 안내를 엔진 단계에서
만들고, 반영은 그 값을 싣기만 한다. 안내 문장·대상은 예전과 같다(test_spec_flow의 S7~S8 단언 그대로). 계산과 반영 사이에
조건이 바뀌면 예전처럼 변경안을 열지 않는다(STALE_VERSION). 안내가 늦거나 실패해도 변경안은 안내 없이 연다.
실제 API 호출 없음(TRAVEL_DEMO_SCENARIO=spec).
"""

import asyncio
import threading
import time

import pytest

import schemas
import stubs
from app import core as core_module
from app import main
from test_mvp_demo import Demo, new_id
from test_spec_flow import DAEREUNG, WOLJEONG, YEOMION, confirmed_with_rain_reconfirm, http, say  # noqa: F401
from test_spec_profile import clean  # noqa: F401 (autouse)

pytestmark = pytest.mark.pipeline


def lock_free() -> bool:
    """지금 반영 잠금(저장소 잠금)을 누구도 잡고 있지 않은가. 이 스레드가 잡고 있어도 False다."""
    lock = main.core.store._lock
    if lock._is_owned():
        return False
    got = lock.acquire(blocking=False)
    if got:
        lock.release()
    return got


@pytest.fixture
def watched(monkeypatch):
    """M5 advisories를 감싸 부를 때마다 (스레드 이름, 잠금이 비어 있었나)를 남긴다. 결과는 그대로다."""
    m5 = stubs.load("m5")
    real = m5.advisories
    calls = []

    def advisories(itinerary, snapshot):
        calls.append((threading.current_thread().name, lock_free()))
        return real(itinerary, snapshot)

    monkeypatch.setattr(m5, "advisories", advisories)
    return calls


def rest_draft(http):
    demo = Demo(http)
    say(demo, "저녁 여섯 시까지 돌아와야 해.")
    listed = demo.post("/v1/trips/%s/recommend" % demo.trip_id, base_version=demo.ledger()["version"])
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    return demo, listed, [ids[WOLJEONG], ids[DAEREUNG], ids[YEOMION]]


def test_every_draft_path_makes_the_advisory_outside_the_lock_with_the_same_text(http, watched):
    # 말 코스(S6) → 말 고치기(move) → 버튼 [빠른 순서](revise fastest) → 승인. 안내 문장은 helper가 그대로 단언한다
    confirmed_with_rain_reconfirm(http)
    voice_and_revise = len(watched)
    assert voice_and_revise >= 3
    demo, listed, picked = rest_draft(http)  # 버튼 코스(POST /v1/itineraries)
    made = demo.draft(picked, listed["list_version"])
    assert made["advisories"][0]["text"] == "대릉원, 월정교는 비가 올 때 도착하는 야외 장소예요. 비는 오후 3시쯤 그쳐요."
    assert len(watched) > voice_and_revise
    assert all(free for _, free in watched), watched  # 어느 길도 잠금 안에서 부르지 않았다
    assert all(name.startswith(core_module.ENGINE_THREAD_PREFIX) for name, _ in watched), watched  # 엔진 전용 풀


def test_a_condition_change_between_the_advice_and_the_commit_opens_nothing(http, monkeypatch):
    """안내를 만드는 사이(잠금 밖) 조건이 바뀌면 그 계산으로는 변경안을 열지 않는다(예전과 같은 STALE_VERSION)."""
    demo, listed, picked = rest_draft(http)
    m5 = stubs.load("m5")
    real = m5.advisories

    def advisories(itinerary, snapshot):
        version = main.core.get_ledger(demo.trip_id).version  # HTTP가 아니라 직접(요청 처리 중인 스레드라서)
        changed = main.core.patch_conditions(demo.trip_id, schemas.ConditionPatch(
            request_id=new_id("advice-race"), base_version=version,
            set=[{"key": "companions", "value": "family", "scope": "trip", "source": "touch"}], remove=[]))
        assert changed.version == version + 1
        return real(itinerary, snapshot)

    monkeypatch.setattr(m5, "advisories", advisories)
    before = [p for p in main.core.store.proposals_for_trip(demo.trip_id)]
    response = http.post("/v1/itineraries", json={"request_id": new_id("advice-draft"), "trip_id": demo.trip_id,
                                                  "candidate_ids": picked, "list_version": listed["list_version"]})
    assert response.status_code == 409 and response.json()["code"] in ("STALE_VERSION",), response.text
    assert main.core.store.proposals_for_trip(demo.trip_id) == before  # 아무것도 열지 않았다


def test_a_slow_or_failing_advisory_still_opens_the_draft_without_it(http, monkeypatch):
    demo, listed, picked = rest_draft(http)
    m5 = stubs.load("m5")
    monkeypatch.setattr(main.core, "engine_timeout_s", 1.0)

    def slow(itinerary, snapshot):
        time.sleep(2.0)
        return []

    monkeypatch.setattr(m5, "advisories", slow)
    made = demo.draft(picked, listed["list_version"])
    assert made["advisories"] is None and made["status"] == "open"  # 시간 초과: 안내 없이 연다

    demo, listed, picked = rest_draft(http)

    def broken(itinerary, snapshot):
        raise RuntimeError("안내 실패")

    monkeypatch.setattr(m5, "advisories", broken)
    made = demo.draft(picked, listed["list_version"])
    assert made["advisories"] is None and made["status"] == "open"  # 실패: 예전처럼 안내 없이 연다


def test_advise_outside_skips_the_engine_when_there_is_no_advisory_function(monkeypatch):
    class NoAdvice:
        pass

    monkeypatch.setattr(core_module.stubs, "load", lambda name: NoAdvice())
    called = []
    monkeypatch.setattr(core_module, "call_engine", lambda *a, **k: called.append(a))
    assert asyncio.run(core_module.advise_outside(None, None, 1.0)) is None and called == []


def test_an_old_caller_without_advisories_still_gets_them_inside_the_lock(http, caplog):
    """advisories를 넘기지 않은 호출(옛 경로)도 예전처럼 안내를 싣는다(경고 로그). 지금 서버의 길은 모두 넘긴다."""
    demo, listed, picked = rest_draft(http)
    plan = main.fixed_plan
    with main.core.store.transaction():
        record = main.core.store.get_trip(demo.trip_id)
        stops = [c.place_id for c in record.candidates if c.id in picked]
        ledger = record.ledger
    proposed = plan([p for p in (WOLJEONG, DAEREUNG, YEOMION) if p in stops], ledger)
    w = main.core._work()
    with main.core.store.transaction():
        opened = core_module._op_open_itinerary(w, demo.trip_id, listed["list_version"], picked, proposed,
                                                new_id("old-caller"))
    assert opened.advisories and opened.advisories[0].kind == "rain"
    assert any("잠금 안에서" in r.getMessage() for r in caplog.records)
