"""3-B3 뒤 정리: REST 조건 변경의 무변경 걸러내기, REST 엔진 시간 초과 지표."""

import asyncio

from fastapi.testclient import TestClient

import schemas as s
from app.core import REST_ENGINE_TIMEOUT_S, ENGINE_POOL_SIZE, engine_stats, shutdown_engine_pool
from app.main import fixed_plan, fixed_recommend
from gate_helpers import condition, fresh_core, plan


def patch(core, trip, request_id, version, sets=(), removes=()):
    return core.patch_conditions(trip.id, s.ConditionPatch(request_id=request_id, base_version=version,
                                                           set=list(sets), remove=list(removes)))


def snapshot(core, trip):
    record = core.store.get_trip(trip.id)
    events = [e.type for e in core.bus.history("s")]
    return record.ledger.version, record.trip.list_version, record.trip.condition_version, events


# --- 5. REST 조건 변경도 바뀌는 것만 반영한다 ---------------------------------------------


def test_rest_same_value_does_not_bump_version_or_close_proposal():
    core, trip = fresh_core()
    ledger = patch(core, trip, "p1", 1, [condition("place_type", "전시")])
    # 후보 목록을 지금 조건(v2)으로 다시 받고 코스 초안을 연다.
    listed = asyncio.run(core.recommend(trip.id, s.RecommendRequest(request_id="rec2", base_version=ledger.version),
                                        fixed_recommend))
    proposal = asyncio.run(core.create_itinerary(
        s.ItineraryCreate(request_id="plan-2", trip_id=trip.id, candidate_ids=["candidate-stub-1"],
                          list_version=listed.list_version), fixed_plan)).proposal
    before = snapshot(core, trip)
    candidates = core.store.get_trip(trip.id).candidates

    same = patch(core, trip, "p2", ledger.version, [condition("place_type", "전시")])  # 같은 값 다시
    assert same == core.get_ledger(trip.id) and same.version == ledger.version
    assert snapshot(core, trip) == before                      # 버전·목록 버전·이벤트 그대로
    assert core.store.get_proposal(proposal.id).status == "open"  # 열린 변경안이 말없이 닫히지 않는다
    assert core.store.get_trip(trip.id).candidates == candidates


def test_rest_remove_missing_key_and_empty_patch_are_no_ops():
    core, trip = fresh_core()
    before = snapshot(core, trip)
    assert patch(core, trip, "p1", 1, removes=["없는 키"]).version == 1
    assert patch(core, trip, "p2", 1).version == 1
    assert snapshot(core, trip) == before


def test_rest_real_change_still_bumps_and_closes():
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    ledger = patch(core, trip, "p1", 1, [condition("place_type", "전시")])
    assert ledger.version == 2
    assert core.store.get_proposal(proposal.id).status == "stale"
    changed = patch(core, trip, "p2", 2, [condition("place_type", "공원")])  # 다른 값은 바뀐다
    assert changed.version == 3


def test_rest_no_op_keeps_request_id_idempotency():
    core, trip = fresh_core()
    first = patch(core, trip, "p1", 1, [condition("a", 1)])
    again = patch(core, trip, "p2", first.version, [condition("a", 1)])
    assert again.version == first.version
    replay = patch(core, trip, "p2", first.version, [condition("a", 1)])  # 같은 request_id·같은 본문: 처음 결과
    assert replay.version == first.version
    try:
        patch(core, trip, "p2", first.version, [condition("a", 2)])       # 같은 request_id·다른 본문
    except Exception as error:
        assert getattr(error, "code", None) == s.ErrorCode.REQUEST_ID_REUSED
    else:
        raise AssertionError("REQUEST_ID_REUSED가 나야 한다")


# --- 8. REST 엔진 시간 초과를 센다 ----------------------------------------------------------


def test_metrics_summary_carries_engine_state_and_rest_timeouts():
    from app import main

    shutdown_engine_pool()
    client = TestClient(main.app)
    engine = client.get("/v1/metrics/summary").json()["metrics"]["engine"]
    assert set(engine) == {"abandoned_total", "abandoned_running", "pool_size", "rest_timeouts"}
    assert engine["pool_size"] == ENGINE_POOL_SIZE

    trip = client.post("/v1/trips", json={"request_id": "m-trip", "session_id": "m-session"}).json()
    original = main.fixed_recommend

    def slow(snapshot):
        import time
        time.sleep(1.0)
        return original(snapshot)

    main.core.engine_timeout_s = 0.1
    try:
        main.fixed_recommend = slow
        response = client.post("/v1/trips/%s/recommend" % trip["id"], json={"request_id": "m-rec", "base_version": 1})
    finally:
        main.fixed_recommend = original
        main.core.engine_timeout_s = REST_ENGINE_TIMEOUT_S
        client.post("/v1/trips/%s/end" % trip["id"], json={"request_id": "m-end"})
        shutdown_engine_pool()
    assert response.status_code == 500
    after = client.get("/v1/metrics/summary").json()["metrics"]["engine"]
    assert after["rest_timeouts"] == engine["rest_timeouts"] + 1
    assert after["abandoned_total"] == engine["abandoned_total"] + 1
    assert engine_stats()["rest_timeouts"] == after["rest_timeouts"]
