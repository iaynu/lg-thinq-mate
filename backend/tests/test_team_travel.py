import asyncio
import json

import httpx

from app.agent import VoiceAgent
from app.team_travel import TeamTravel

ROUTE = {
    "route_id": "team_route", "origin": {"lat": 37.7, "lng": 128.9},
    "destination_place_id": "team_destination", "waypoint_ids": ["team_place"],
    "distance_m": 3500, "duration_sec": 350,
}


def test_team_tool_write_waits_for_approval_and_reuses_key_on_retry():
    async def run():
        requests = []

        def serve(request):
            requests.append(request)
            if len(requests) == 1:
                raise httpx.ReadTimeout("simulated timeout", request=request)
            return httpx.Response(200, json={"ok": True, "data": {"route": ROUTE}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as http:
            agent = VoiceAgent(TeamTravel(http, "https://team.test/voice", "fixture-token", "opaque-session"))
            request_turn = agent.record_user("request")
            proposal = await agent.execute("add_waypoint", '{"place_id":"team_place"}', request_turn)
            assert proposal.mode == "live"
            assert proposal.status == "confirmation_required"
            assert requests == []

            args = json.dumps({"action_id": proposal.data["action_id"]})
            first = agent.record_user("approval-1")
            first.set_transcript("네, 진행해 주세요.")
            failed = await agent.execute("confirm_pending_action", args, first)
            assert failed.error_code == "team_timeout"
            assert agent.travel.route is None

            second = agent.record_user("approval-2")
            second.set_transcript("네, 진행해 주세요.")
            accepted = await agent.execute("confirm_pending_action", args, second)
            assert accepted.status == "completed"
            assert agent.travel.route.waypoint_ids == ("team_place",)

        assert len(requests) == 2
        for request in requests:
            assert request.url.path == "/voice/tools/add_waypoint"
            assert request.headers["authorization"] == "Bearer fixture-token"
            assert request.headers["idempotency-key"] == proposal.data["action_id"]
            assert json.loads(request.content) == {
                "session_id": "opaque-session", "arguments": {"place_id": "team_place"},
            }

    asyncio.run(run())


def test_invalid_team_payload_does_not_return_mock_data():
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json={"ok": True, "data": {"places": [{}]}}),
        )) as http:
            agent = VoiceAgent(TeamTravel(http, "http://127.0.0.1:8010", "", "session"))
            result = await agent.execute("get_saved_places", "{}", None)
            assert result.mode == "live"
            assert result.error_code == "team_invalid_response"
            assert agent.travel.places == {}
    asyncio.run(run())
