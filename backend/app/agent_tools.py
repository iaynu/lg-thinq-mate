from dataclasses import dataclass
from datetime import date as CalendarDate
from datetime import datetime, timedelta, timezone
from math import asin, cos, radians, sin, sqrt
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
KST = timezone(timedelta(hours=9))


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Coordinates(Arguments):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class Place(Coordinates):
    place_id: str
    name: str
    region: str
    category: str
    parking_available: bool
    opening_hours: str


class PlaceFilter(Arguments):
    region: Identifier | None = Field(default=None, description="지역명. 예: 강릉.")
    category: Identifier | None = Field(default=None, description="장소 분류. 예: 카페, 식당, 관광지.")


class PlaceArgs(Arguments):
    place_id: Identifier


class VideoArgs(Arguments):
    video_id: Identifier
    timestamp_sec: float | None = Field(default=None, ge=0)


class NearbyArgs(Coordinates):
    radius_m: int = Field(ge=1, le=50_000)
    category: Identifier | None = None


class RouteArgs(Arguments):
    origin: Coordinates | None = None
    destination_place_id: Identifier
    waypoint_ids: list[Identifier] = Field(default_factory=list, max_length=10)


class WaypointArgs(PlaceArgs):
    route_id: Identifier | None = None


class ScheduleArgs(Arguments):
    date: CalendarDate | None = None


class ConfirmArgs(Arguments):
    action_id: Identifier


class Route(BaseModel):
    route_id: str
    origin: Coordinates
    destination_place_id: str
    waypoint_ids: tuple[str, ...] = ()
    distance_m: int
    duration_sec: int


class ToolResult(BaseModel):
    ok: bool = True
    mode: Literal["mock", "live"] = "mock"
    status: Literal["completed", "confirmation_required", "cancelled", "error"] = "completed"
    data: dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    elapsed_ms: int | None = None


@dataclass(frozen=True)
class ProposedChange:
    summary: str
    route: Route | None = None
    place_to_save: Place | None = None
    tool_name: str | None = None
    arguments: dict | None = None

    def details(self) -> dict:
        data = {"summary": self.summary}
        if self.route:
            data["route"] = self.route.model_dump(mode="json")
        if self.place_to_save:
            data["place"] = self.place_to_save.model_dump(mode="json")
        return data


class TravelError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


TOOL_SCHEMAS: dict[str, tuple[type[Arguments], str]] = {
    "get_current_location": (Arguments, "모의 현재 위치와 좌표, GPS 관측 시각 조회."),
    "get_saved_places": (PlaceFilter, "TV나 세션에 저장된 장소 조회. 지역과 유형으로 거를 수 있음."),
    "save_place": (PlaceArgs, "해당 장소를 저장할 변경안을 제시. 음성으로 승인받아야 반영됨."),
    "analyze_video": (VideoArgs, "모의 여행 영상의 장소 조회. 데모 영상 ID는 demo_gangneung."),
    "search_nearby_places": (NearbyArgs, "주어진 위도·경도와 반경 내의 모의 장소를 거리순으로 검색."),
    "get_place_details": (PlaceArgs, "장소의 주차 가능 여부나 영업시간 등의 모의 정보 조회."),
    "create_travel_route": (RouteArgs, "목적지와 경유지를 포함한 새 모의 경로를 제안. 사용자 승인 필요."),
    "add_waypoint": (WaypointArgs, "현재 또는 지정된 모의 경로에 장소를 경유지로 추가할 변경안 생성."),
    "remove_waypoint": (WaypointArgs, "현재 또는 지정된 모의 경로에서 장소를 제거할 변경안 생성."),
    "get_travel_schedule": (ScheduleArgs, "모의 여행 일정과 현재 경로 조회. 날짜 생략 시 한국 시간으로 오늘."),
    "get_pending_messages": (Arguments, "모의 미확인 메시지와 발신자 조회."),
    "confirm_pending_action": (ConfirmArgs, "변경안을 안내한 뒤 사용자에게 명시적으로 승인을 받았을 때만 적용."),
    "cancel_pending_action": (ConfirmArgs, "요청한 변경안을 사용자가 취소하거나 거절하면 폐기."),
}


def tool_definitions() -> list[dict]:
    return [
        {"type": "function", "name": name, "description": description, "parameters": schema.model_json_schema()}
        for name, (schema, description) in TOOL_SCHEMAS.items()
    ]


def distance_m(first: Coordinates, second: Coordinates) -> int:
    lat1, lat2 = radians(first.lat), radians(second.lat)
    delta_lng = radians(second.lng - first.lng)
    value = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lng / 2) ** 2
    return round(12_742_000 * asin(min(1, sqrt(value))))


DEMO_PLACES = (
    Place(place_id="place_001", name="안목해변 카페", region="강릉", category="카페",
          lat=37.7726, lng=128.9483, parking_available=True, opening_hours="10:00–21:00"),
    Place(place_id="place_002", name="경포 호수 카페", region="강릉", category="카페",
          lat=37.7943, lng=128.8996, parking_available=False, opening_hours="11:00–20:00"),
    Place(place_id="place_003", name="초당 두부마을", region="강릉", category="식당",
          lat=37.7894, lng=128.9163, parking_available=True, opening_hours="09:00–20:00"),
    Place(place_id="place_004", name="경포해변", region="강릉", category="관광지",
          lat=37.8050, lng=128.9088, parking_available=True, opening_hours="상시"),
)

REGION_ALIASES = {"gangneung": "강릉", "gangneungsi": "강릉", "gangneungcity": "강릉", "강릉시": "강릉"}
CATEGORY_ALIASES = {
    "cafe": "카페", "café": "카페", "cafes": "카페", "cafés": "카페", "coffeeshop": "카페", "커피숍": "카페",
    "restaurant": "식당", "restaurants": "식당", "맛집": "식당",
    "touristattraction": "관광지", "attraction": "관광지", "명소": "관광지",
}


def filter_term(value: str | None, aliases: dict[str, str]) -> str:
    term = "".join(character for character in (value or "").casefold() if character.isalnum())
    return aliases.get(term, term)


class MockTravel:
    def __init__(self):
        self.places = {place.place_id: place for place in DEMO_PLACES}
        self.saved = dict.fromkeys(("place_001", "place_002", "place_003"))
        self.location = Coordinates(lat=37.7635, lng=128.8993)
        self.selected_place_id: str | None = None
        self.received_messages: dict[str, dict] = {}
        self.route_notice: dict | None = None
        self.route = self.calculate_route("route_001", self.location, "place_004", ())
        self.today = datetime.now(KST).date()
        self.started_at = datetime.now(KST).isoformat(timespec="seconds")

    def place(self, place_id: str) -> Place:
        try:
            return self.places[place_id]
        except KeyError as error:
            raise TravelError("place_not_found", "해당 모의 장소를 찾지 못했습니다.") from error

    def calculate_route(self, route_id: str, origin: Coordinates, destination: str, waypoints: tuple[str, ...]) -> Route:
        parts = [origin, *(self.place(place_id) for place_id in waypoints), self.place(destination)]
        estimate = round(sum(distance_m(a, b) for a, b in zip(parts, parts[1:])) * 1.3)
        return Route(
            route_id=route_id, origin=origin, destination_place_id=destination,
            waypoint_ids=waypoints, distance_m=estimate, duration_sec=round(estimate / 9),
        )

    def get_current_location(self, _args: Arguments):
        return {**self.location.model_dump(), "accuracy_m": 25, "measured_at": self.started_at, "region": "강릉"}

    def get_saved_places(self, args: PlaceFilter):
        places = [self.place(place_id) for place_id in self.saved]
        region = filter_term(args.region, REGION_ALIASES)
        category = filter_term(args.category, CATEGORY_ALIASES)
        return {"places": [
            place for place in places
            if region in place.region and category in place.category
        ]}

    def save_place(self, args: PlaceArgs):
        place = self.place(args.place_id)
        if place.place_id in self.saved:
            return {"place": place, "already_saved": True}
        return ProposedChange(f"{place.name} 저장", place_to_save=place)

    def analyze_video(self, args: VideoArgs):
        if args.video_id != "demo_gangneung":
            raise TravelError("video_not_found", "모의 영상 ID demo_gangneung을 사용할 수 있습니다.")
        scenes = [(0, 90, "place_001"), (90, 160, "place_003"), (160, 250, "place_004")]
        return {"places": [
            {**self.place(place_id).model_dump(), "start_sec": start, "end_sec": end}
            for start, end, place_id in scenes
            if args.timestamp_sec is None or start <= args.timestamp_sec < end
        ]}

    def search_nearby_places(self, args: NearbyArgs):
        category = filter_term(args.category, CATEGORY_ALIASES)
        matches = [
            {**place.model_dump(), "distance_m": distance_m(args, place)}
            for place in self.places.values()
            if category in place.category
        ]
        return {"places": sorted(
            (place for place in matches if place["distance_m"] <= args.radius_m),
            key=lambda place: place["distance_m"],
        )}

    def get_place_details(self, args: PlaceArgs):
        place = self.place(args.place_id)
        self.selected_place_id = place.place_id
        return {"place": place}

    def create_travel_route(self, args: RouteArgs):
        destination = self.place(args.destination_place_id)
        ids = tuple(args.waypoint_ids)
        if destination.place_id in ids or len(set(ids)) != len(ids):
            raise TravelError("invalid_waypoints", "중복 경유지와 목적지는 경유지 목록에서 빼 주세요.")
        route = self.calculate_route("route_" + uuid4().hex[:8], args.origin or self.location, destination.place_id, ids)
        return ProposedChange(f"{destination.name} 방향의 새 경로 적용", route=route)

    def add_waypoint(self, args: WaypointArgs):
        place, route = self.waypoint_route(args)
        if place.place_id == route.destination_place_id:
            raise TravelError("destination_is_waypoint", "이미 현재 경로의 목적지입니다.")
        if place.place_id in route.waypoint_ids:
            return {"route": route, "already_added": True}
        if len(route.waypoint_ids) >= 10:
            raise TravelError("waypoint_limit", "이 모의 경로에 경유지가 이미 10개 있습니다.")
        new_route = self.calculate_route(route.route_id, route.origin, route.destination_place_id, (*route.waypoint_ids, place.place_id))
        return ProposedChange(f"{place.name} 경유지 추가", route=new_route)

    def remove_waypoint(self, args: WaypointArgs):
        place, route = self.waypoint_route(args)
        if place.place_id not in route.waypoint_ids:
            raise TravelError("waypoint_not_found", "현재 경로에 해당 경유지가 없습니다.")
        remaining = tuple(place_id for place_id in route.waypoint_ids if place_id != place.place_id)
        new_route = self.calculate_route(route.route_id, route.origin, route.destination_place_id, remaining)
        return ProposedChange(f"{place.name} 경유지 제거", route=new_route)

    def waypoint_route(self, args: WaypointArgs) -> tuple[Place, Route]:
        if args.route_id is not None and args.route_id != self.route.route_id:
            raise TravelError("route_not_found", "현재 모의 경로를 확인해 주세요.")
        return self.place(args.place_id), self.route

    def get_travel_schedule(self, args: ScheduleArgs):
        day = args.date or self.today
        items = [
            {"time": "13:00", "title": "초당 두부마을 점심", "place_id": "place_003"},
            {"time": "15:00", "title": "경포해변 산책", "place_id": "place_004"},
        ] if day == self.today else []
        return {
            "date": day.isoformat(), "items": items, "route": self.route,
            "route_destination": self.place(self.route.destination_place_id).name,
            "waypoints": [self.place(place_id).name for place_id in self.route.waypoint_ids],
            "selected_place_id": self.selected_place_id,
            "route_notice": self.route_notice,
        }

    def get_pending_messages(self, _args: Arguments):
        return {"messages": [
            *self.received_messages.values(),
            {"message_id": "msg_demo_01", "sender": "가족", "summary": "도착하면 연락해 줘."},
        ]}

    def apply(self, change: ProposedChange) -> dict:
        if change.route:
            self.route = change.route
        if change.place_to_save:
            self.saved[change.place_to_save.place_id] = None
        return change.details()
