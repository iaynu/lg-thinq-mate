"""턴·승인 게이트 테스트가 함께 쓰는 도구."""

import asyncio
import itertools

import httpx
from fastapi.testclient import TestClient

from app.core import Core
from app.events import EventBus
from app.main import app
from app.metrics import MetricStore
from app.store import MemoryStore
from schemas import ConditionPatch, ItineraryCreate, RecommendRequest, TripConditionInput, TripCreate

client = TestClient(app)
_ids = itertools.count(1)


def rid(prefix="r"):
    return "{}-{}".format(prefix, next(_ids))


def new_trip(session="s1"):
    """여행 + 후보 목록 v1. (trip, candidate_id)를 돌려준다."""
    trip = client.post("/v1/trips", json={"request_id": rid("trip"), "session_id": session}).json()
    rec = client.post("/v1/trips/" + trip["id"] + "/recommend",
                      json={"request_id": rid("rec"), "base_version": 1}).json()
    return trip, rec["candidates"][0]["id"]


def open_proposal(trip, candidate, request_id=None):
    response = client.post("/v1/itineraries", json={
        "request_id": request_id or rid("plan"), "trip_id": trip["id"],
        "candidate_ids": [candidate], "list_version": 1,
    })
    assert response.status_code == 200, response.text
    return response.json()["proposal"]


def decision_body(base_version, decision="approve", input_mode="touch", request_id=None):
    return {"request_id": request_id or rid("dec"), "base_version": base_version,
            "decision": decision, "input_mode": input_mode}


def decide(proposal_id, **kwargs):
    return client.post("/v1/proposals/" + proposal_id + "/decision", json=decision_body(**kwargs))


def patch_body(base_version, key="place_type", value="전시", request_id=None):
    return {"request_id": request_id or rid("patch"), "base_version": base_version,
            "set": [{"key": key, "value": value, "scope": "trip", "source": "utterance"}]}


def gather(*requests):
    """여러 요청을 한 이벤트 루프에서 동시에 보낸다. requests: (method, url, json)."""

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            return await asyncio.gather(*(c.request(m, u, json=j) for m, u, j in requests))

    return asyncio.run(run())


def events(session, type_=None):
    from app.events import bus

    return [e for e in bus.history(session) if type_ is None or e.type == type_]


# --- 저장소·버스를 새로 만든 Core(순서 뒤섞기 테스트용) --------------------------


def fresh_core():
    from app.fixtures import load
    from schemas import RecommendResponse

    core = Core(MemoryStore(), EventBus(), MetricStore())
    trip = core.create_trip(TripCreate(request_id="t", session_id="s"))
    core.recommend(trip.id, RecommendRequest(request_id="rec", base_version=1),
                   lambda r: load("recommend", RecommendResponse))
    return core, trip


def plan(core, trip, request_id, created_by=None):
    from app.fixtures import load
    from schemas import Itinerary

    body = ItineraryCreate(request_id=request_id, trip_id=trip.id,
                           candidate_ids=["candidate-stub-1"], list_version=1)
    return core.create_itinerary(body, lambda r: load("itinerary", Itinerary), created_by).proposal


def set_condition(core, trip_id, key, request_id):
    """지금 원장 버전으로 조건 하나를 바꾼다(턴 결과를 흉내 낸다)."""
    version = core.get_ledger(trip_id).version
    body = ConditionPatch(request_id=request_id, base_version=version, set=[
        TripConditionInput(key=key, value=True, scope="trip", source="utterance")])
    return core.patch_conditions(trip_id, body)
