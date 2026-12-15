import asyncio
import json
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from .agent_tools import Arguments, Coordinates, distance_m

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Detail = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Priority = Literal["low", "normal", "high"]
PRIORITY = {"high": 0, "normal": 1, "low": 2}
NOTICE_GAP = timedelta(seconds=8)
DUPLICATE_WINDOW = timedelta(minutes=5)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PlaceNotice(Arguments):
    place_id: Label
    place_name: Label


class DistanceNotice(PlaceNotice):
    distance_m: int = Field(ge=0, le=100_000)


class RouteNotice(Arguments):
    route_id: Label
    summary: Detail


class MessageNotice(Arguments):
    message_id: Label
    sender: Label
    summary: Detail


class ScheduleNotice(Arguments):
    item_id: Label
    title: Label
    starts_at: AwareDatetime


class Event(Arguments):
    event_id: Label
    source: Label
    mode: Literal["mock", "live"] = "mock"
    priority: Priority = "normal"
    occurred_at: AwareDatetime = Field(default_factory=utcnow)
    expires_at: AwareDatetime | None = None

    @property
    def expiration(self) -> datetime:
        return self.expires_at or self.occurred_at + timedelta(minutes=2)

    @model_validator(mode="after")
    def check_expiration(self):
        if not self.occurred_at < self.expiration <= self.occurred_at + timedelta(hours=1):
            raise ValueError("이벤트 만료 시간은 발생 후 1시간 이내여야 합니다.")
        return self


class NearbyPlace(Event):
    event_type: Literal["NEARBY_SAVED_PLACE"]
    data: DistanceNotice


class Destination(Event):
    event_type: Literal["DESTINATION_APPROACHING"]
    data: DistanceNotice


class ClosedPlace(Event):
    event_type: Literal["PLACE_CLOSED"]
    data: PlaceNotice


class ChangedRoute(Event):
    event_type: Literal["ROUTE_CHANGED"]
    data: RouteNotice


class NewMessage(Event):
    event_type: Literal["NEW_MESSAGE"]
    data: MessageNotice


class ScheduleReminder(Event):
    event_type: Literal["TRAVEL_SCHEDULE_REMINDER"]
    data: ScheduleNotice


TravelEvent = Annotated[
    NearbyPlace | Destination | ClosedPlace | ChangedRoute | NewMessage | ScheduleReminder,
    Field(discriminator="event_type"),
]


def event_label(event: TravelEvent) -> str:
    if isinstance(event, (NearbyPlace, Destination, ClosedPlace)):
        return event.data.place_name
    if isinstance(event, NewMessage):
        return event.data.sender + " · 새 메시지"
    if isinstance(event, ScheduleReminder):
        return event.data.title
    return "모의 경로 변경" if event.mode == "mock" else "경로 변경"


def announcement(event: TravelEvent) -> str:
    prefix = "모의 " if event.mode == "mock" else ""
    if isinstance(event, NearbyPlace):
        return f"{prefix}위치 알림입니다. 저장하신 {event.data.place_name}까지 약 {event.data.distance_m}미터 남았어요. 경로에 들를까요?"
    if isinstance(event, Destination):
        return f"{prefix}위치 알림입니다. 목적지 {event.data.place_name}까지 약 {event.data.distance_m}미터 남았어요."
    if isinstance(event, ClosedPlace):
        return f"{prefix}영업 알림입니다. {event.data.place_name}의 영업이 종료됐어요."
    if isinstance(event, NewMessage):
        return f"{prefix}메시지 알림입니다. {event.data.sender}님에게 새 메시지가 왔어요. 내용을 확인할까요?"
    if isinstance(event, ScheduleReminder):
        return f"{prefix}일정 알림입니다. {event.data.title} 일정이 예정돼 있어요."
    return f"{prefix}경로 알림입니다. 여행 경로가 변경됐어요. 변경 내용을 확인할까요?"


def event_key(event: TravelEvent) -> tuple[str, str]:
    if isinstance(event, (NearbyPlace, Destination, ClosedPlace)):
        subject = event.data.place_id
    elif isinstance(event, NewMessage):
        subject = event.data.message_id
    elif isinstance(event, ScheduleReminder):
        subject = f"{event.data.item_id}:{event.data.starts_at.astimezone(timezone.utc).isoformat()}"
    else:
        subject = f"{event.data.route_id}:{event.data.summary}"
    return event.event_type, subject


class EventInbox:
    def __init__(self):
        self.pending: list[TravelEvent] = []
        self.history: deque[dict] = deque(maxlen=24)
        self.event_ids: dict[str, datetime] = {}
        self.subjects: dict[tuple[str, str], datetime] = {}
        self.last_notice: datetime | None = None
        self.last_location: Coordinates | None = None
        self.gps_inside: set[tuple[str, str]] = set()
        self.in_flight: TravelEvent | None = None
        self.changed = asyncio.Event()
        self.listeners = 0
        self.links = 0

    def record(self, event: TravelEvent, status: str, now: datetime):
        self.history.append({
            "event_id": event.event_id, "event_type": event.event_type, "priority": event.priority,
            "source": event.source, "label": event_label(event), "status": status, "at": now.isoformat(),
        })
        self.changed.set()

    def expire(self, now: datetime):
        for event in self.pending[:]:
            if event.expiration <= now:
                self.pending.remove(event)
                self.record(event, "expired", now)
        self.event_ids = {key: until for key, until in self.event_ids.items() if until > now}
        self.subjects = {key: until for key, until in self.subjects.items() if until > now}

    def submit(self, event: TravelEvent, now: datetime | None = None) -> str:
        now = now or utcnow()
        self.expire(now)
        if event.expiration <= now:
            self.record(event, "expired", now)
            return "expired"
        if event.event_id in self.event_ids or event_key(event) in self.subjects:
            self.record(event, "duplicate", now)
            return "duplicate"
        if len(self.pending) >= 32:
            self.record(event, "full", now)
            return "full"
        self.event_ids[event.event_id] = max(now + DUPLICATE_WINDOW, event.expiration)
        self.subjects[event_key(event)] = now + DUPLICATE_WINDOW
        self.pending.append(event)
        self.record(event, "queued", now)
        return "queued"

    def next_event(self, now: datetime) -> TravelEvent | None:
        self.expire(now)
        if self.in_flight or (self.last_notice and now < self.last_notice + NOTICE_GAP):
            return None
        ready = (event for event in self.pending if event.occurred_at <= now)
        return min(ready, key=lambda event: (PRIORITY[event.priority], event.occurred_at), default=None)

    def claim(self, event_id: str, now: datetime) -> TravelEvent | None:
        event = self.next_event(now)
        if event is None or event.event_id != event_id:
            return None
        self.in_flight = event
        self.pending.remove(event)
        self.changed.set()
        return event

    def finish(self, event: TravelEvent, status: str, now: datetime):
        if self.in_flight is not event:
            return
        self.in_flight = None
        if status == "retry":
            self.pending.append(event)
            self.changed.set()
            return
        self.last_notice = now
        self.record(event, status, now)

    def observe_location(self, location: Coordinates, travel, now: datetime | None = None, mode: Literal["mock", "live"] = "mock") -> list[str]:
        now = now or utcnow()
        self.last_location = location
        entered = []
        target = travel.route.destination_place_id if travel.route else None
        candidates = [("DESTINATION_APPROACHING", target, 500, 700)] if target in travel.places else []
        candidates.extend(("NEARBY_SAVED_PLACE", place_id, 800, 1000) for place_id in travel.saved if place_id != target)
        inside = set()
        for kind, place_id, enter_distance, exit_distance in candidates:
            place = travel.place(place_id)
            gap = distance_m(location, place)
            key = (kind, place_id)
            if gap > (exit_distance if key in self.gps_inside else enter_distance):
                continue
            inside.add(key)
            if key in self.gps_inside:
                continue
            data = DistanceNotice(place_id=place_id, place_name=place.name, distance_m=gap)
            extras = {"event_id": "gps_" + uuid4().hex, "source": "location_service", "occurred_at": now, "data": data, "mode": mode}
            if kind == "DESTINATION_APPROACHING":
                event = Destination(event_type="DESTINATION_APPROACHING", priority="high", **extras)
            else:
                event = NearbyPlace(event_type="NEARBY_SAVED_PLACE", **extras)
            entered.append(self.submit(event, now))
        self.gps_inside = inside
        return entered

    def snapshot(self) -> dict:
        event = self.next_event(utcnow())
        return {
            "pending": len(self.pending), "next_event_id": event.event_id if event else None,
            "history": list(reversed(self.history)),
        }

    async def stream(self):
        previous = None
        self.listeners += 1
        try:
            while True:
                self.changed.clear()
                snapshot = self.snapshot()
                if snapshot != previous:
                    yield "data: " + json.dumps(snapshot, ensure_ascii=False) + "\n\n"
                    previous = snapshot
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=1)
                except TimeoutError:
                    continue
        finally:
            self.listeners -= 1


class EventRegistry:
    def __init__(self):
        self.channels: dict[str, EventInbox] = {}

    def subscribe(self, channel: str) -> EventInbox | None:
        inbox = self.channels.get(channel)
        if inbox is not None:
            return inbox
        if len(self.channels) >= 64:
            unused = next((key for key, entry in self.channels.items() if not entry.listeners and not entry.links), None)
            if unused is None:
                return None
            self.channels.pop(unused)
        inbox = self.channels[channel] = EventInbox()
        return inbox
