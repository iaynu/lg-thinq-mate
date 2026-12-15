import asyncio
import json

from app.agent import VoiceAgent


def test_mock_travel_reads_locations_and_saved_places_with_session_context():
    async def run():
        agent = VoiceAgent()
        turn = agent.record_user("query")
        found = await agent.execute("get_saved_places", '{"region":"강릉","category":"카페"}', turn)
        assert found.mode == "mock"
        places = found.model_dump(mode="json")["data"]["places"]
        assert [place["place_id"] for place in places] == ["place_001", "place_002"]
        romanized = await agent.execute("get_saved_places", '{"region":"Gangneung","category":"cafe"}', turn)
        assert romanized.data == found.data
        detail_turn = agent.record_user("detail")
        detail_turn.set_transcript("첫 번째 카페는 주차가 가능한가요?")
        place = await agent.execute("get_place_details", '{"place_id":"place_002"}', detail_turn)
        assert place.data["place"].place_id == "place_001"
        assert place.data["place"].parking_available is True
        route = await agent.execute("get_travel_schedule", "{}", turn)
        assert route.data["selected_place_id"] == "place_001"
        followup = agent.record_user("followup")
        followup.set_transcript("그 카페를 경유지로 넣어 주세요.")
        proposal = await agent.execute("add_waypoint", '{"place_id":"place_002"}', followup)
        assert proposal.data["route"]["waypoint_ids"] == ["place_001"]

        nearby = await agent.execute("search_nearby_places", '{"lat":37.765,"lng":128.9,"radius_m":20000,"category":"Coffee shop"}', turn)
        assert {place["place_id"] for place in nearby.data["places"]} == {"place_001", "place_002"}
        invalid = await agent.execute("search_nearby_places", '{"lat":91,"lng":128,"radius_m":500}', turn)
        assert invalid.error_code == "invalid_arguments"
        video = await agent.execute("analyze_video", '{"video_id":"demo_gangneung","timestamp_sec":100}', turn)
        assert video.data["places"][0]["place_id"] == "place_003"

    asyncio.run(run())


def test_route_change_requires_the_next_separate_user_approval_and_is_isolated():
    async def run():
        agent = VoiceAgent()
        turn = agent.record_user("request")
        turn.set_transcript("네.")
        proposal = await agent.execute("add_waypoint", '{"place_id":"place_001"}', turn)
        assert proposal.status == "confirmation_required"
        args = json.dumps({"action_id": proposal.data["action_id"]})
        assert agent.travel.route.waypoint_ids == ()
        assert (await agent.execute("confirm_pending_action", args, turn)).error_code == "confirmation_required"

        unrelated = agent.record_user("unrelated")
        unrelated.set_transcript("네 말고 다른 곳으로 가자.")
        assert (await agent.execute("confirm_pending_action", args, unrelated)).error_code == "confirmation_required"
        assert agent.travel.route.waypoint_ids == ()

        repeat = await agent.execute("add_waypoint", '{"place_id":"place_001"}', unrelated)
        assert repeat.data["action_id"] == proposal.data["action_id"]
        user_approval = agent.record_user("approval")
        pending_result = asyncio.create_task(agent.execute("confirm_pending_action", args, user_approval))
        await asyncio.sleep(0)
        assert agent.travel.route.waypoint_ids == ()
        user_approval.set_transcript("네, 진행해 주세요.")
        result = await pending_result
        assert result.status == "completed"
        assert agent.travel.route.waypoint_ids == ("place_001",)

        assert (await agent.execute("confirm_pending_action", args, user_approval)).error_code == "action_not_found"
        assert VoiceAgent().travel.route.waypoint_ids == ()

    asyncio.run(run())


def test_rejects_expired_actions_and_supports_cancelling_save_requests():
    async def run():
        agent = VoiceAgent()
        start = agent.record_user("request")
        first = await agent.execute("save_place", '{"place_id":"place_004"}', start)
        assert first.status == "confirmation_required"
        assert "place_004" not in agent.travel.saved
        agent.pending.deadline = 0
        expired = await agent.execute("confirm_pending_action", json.dumps({"action_id": first.data["action_id"]}), start)
        assert expired.error_code == "action_not_found"

        proposal = await agent.execute("save_place", '{"place_id":"place_004"}', start)
        stop = agent.record_user("cancel")
        stop.set_transcript("아니요, 취소해 주세요.")
        cancelled = await agent.execute("cancel_pending_action", json.dumps({"action_id": proposal.data["action_id"]}), stop)
        assert cancelled.status == "cancelled"
        assert "place_004" not in agent.travel.saved

    asyncio.run(run())
