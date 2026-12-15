import asyncio
import json
from datetime import datetime, timedelta, timezone

from app.agent import VoiceAgent
from app.agent_tools import Coordinates, MockTravel
from app.events import EventInbox, MessageNotice, NewMessage

NOW = datetime(2026, 12, 6, 3, tzinfo=timezone.utc)


def message(identifier, priority="normal", when=NOW, *, subject=None, expires=None):
    return NewMessage(
        event_id=identifier, event_type="NEW_MESSAGE", source="demo", priority=priority,
        occurred_at=when, expires_at=expires,
        data=MessageNotice(message_id=subject or identifier, sender="가족", summary="도착하면 연락해 줘."),
    )


def test_priority_time_expiration_and_duplicate_subject():
    inbox = EventInbox()
    lower = message("low", "low")
    higher = message("high", "high", NOW + timedelta(seconds=1))
    earlier = message("earlier", "high")
    expired = message("expired", when=NOW - timedelta(minutes=4), expires=NOW - timedelta(minutes=1))
    assert inbox.submit(expired, NOW) == "expired"
    assert inbox.submit(lower, NOW) == "queued"
    assert inbox.submit(higher, NOW) == "queued"
    assert inbox.submit(earlier, NOW) == "queued"
    assert inbox.submit(message("second_delivery", subject="high"), NOW) == "duplicate"
    time = NOW + timedelta(seconds=2)
    assert inbox.next_event(time) is earlier
    assert inbox.claim("high", time) is None
    assert inbox.claim("earlier", time) is earlier
    assert inbox.next_event(time) is None
    inbox.finish(earlier, "sent", time)
    assert inbox.next_event(time + timedelta(seconds=7)) is None
    assert inbox.next_event(time + timedelta(seconds=8)) is higher


def test_failed_queue_send_can_retry_and_pending_events_expire():
    inbox = EventInbox()
    item = message("msg")
    inbox.submit(item, NOW)
    assert inbox.claim(item.event_id, NOW) is item
    inbox.finish(item, "retry", NOW)
    assert inbox.next_event(NOW) is item
    assert inbox.next_event(NOW + timedelta(minutes=3)) is None
    assert inbox.history[-1]["status"] == "expired"


def test_gps_entry_uses_saved_places_and_destination_with_hysteresis():
    inbox = EventInbox()
    travel = MockTravel()
    near = Coordinates(lat=37.7748, lng=128.9449)
    assert inbox.observe_location(near, travel, NOW) == ["queued"]
    event = inbox.next_event(NOW)
    assert event.event_type == "NEARBY_SAVED_PLACE"
    assert event.data.place_id == "place_001"
    assert 0 < event.data.distance_m < 800
    later = NOW + timedelta(minutes=6)
    assert inbox.observe_location(near, travel, later) == []
    assert inbox.observe_location(Coordinates(lat=37.75, lng=128.85), travel, later) == []
    assert inbox.observe_location(near, travel, later) == ["queued"]
    assert inbox.observe_location(Coordinates(lat=37.804, lng=128.9088), travel, later) == ["queued"]
    assert inbox.next_event(later).event_type == "DESTINATION_APPROACHING"


def test_nearby_followup_starts_once_when_transcription_event_arrives_first():
    class Socket:
        def __init__(self):
            self.incoming = asyncio.Queue()
            self.outgoing = asyncio.Queue()

        def __aiter__(self):
            return self

        async def __anext__(self):
            event = await self.incoming.get()
            if event is None:
                raise StopAsyncIteration
            return json.dumps(event)

        async def send(self, data):
            await self.outgoing.put(json.loads(data))

    async def run():
        voice = VoiceAgent()
        socket = Socket()
        inbox = EventInbox()
        inbox.observe_location(Coordinates(lat=37.7748, lng=128.9449), voice.travel, NOW)
        event_id = inbox.next_event(NOW).event_id
        await voice.announce(socket, inbox.claim(event_id, NOW), inbox)
        assert (await socket.outgoing.get())["response"]["metadata"] == {"jarvis_notice": event_id}
        task = asyncio.create_task(voice.listen(socket))
        await socket.incoming.put({"type": "response.created", "response": {"id": "notice"}})
        await socket.incoming.put({"type": "response.done", "response": {"id": "notice", "status": "completed"}})
        await socket.incoming.put({
            "type": "conversation.item.input_audio_transcription.completed", "item_id": "user",
            "transcript": "네, 거기로 가주세요.",
        })
        await socket.incoming.put({"type": "input_audio_buffer.committed", "item_id": "user"})
        followup = await asyncio.wait_for(socket.outgoing.get(), timeout=1)
        assert followup["response"]["tool_choice"]["name"] == "add_waypoint"
        assert voice.travel.route.waypoint_ids == ()
        await socket.incoming.put(None)
        await task
        assert socket.outgoing.empty()

    asyncio.run(run())
