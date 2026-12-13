"""턴·승인 게이트 테스트가 함께 쓰는 도구."""

import asyncio
import itertools
from datetime import datetime, timezone

import httpx
from fastapi.testclient import TestClient

from app.core import Core
from app.events import EventBus
from app.main import app, fixed_plan, fixed_recommend
from app.metrics import MetricStore
from app.store import MemoryStore
from schemas import ItineraryCreate, RecommendRequest, TripConditionInput, TripCreate, TurnReply

NOW = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)  # 테스트에서 basis.project(now=...)에 넘기는 시각

client = TestClient(app)
_ids = itertools.count(1)
REPLY = TurnReply(template_id="t", text="네")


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


def condition(key, value=True):
    return TripConditionInput(key=key, value=value, scope="trip", source="utterance")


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
    core = Core(MemoryStore(), EventBus(), MetricStore())
    trip = core.create_trip(TripCreate(request_id="t", session_id="s"))
    asyncio.run(core.recommend(trip.id, RecommendRequest(request_id="rec", base_version=1), fixed_recommend))
    return core, trip


def plan(core, trip, request_id):
    body = ItineraryCreate(request_id=request_id, trip_id=trip.id,
                           candidate_ids=["candidate-stub-1"], list_version=1)
    return asyncio.run(core.create_itinerary(body, fixed_plan)).proposal
