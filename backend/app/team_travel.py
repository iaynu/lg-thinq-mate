from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from .agent_tools import Arguments, Coordinates, Place, ProposedChange, Route, TravelError

WRITES = {
    "save_place": "장소 저장",
    "create_travel_route": "새 경로 적용",
    "add_waypoint": "경유지 추가",
    "remove_waypoint": "경유지 제거",
}


class TeamPlace(Place):
    model_config = ConfigDict(extra="allow")


class PlaceData(BaseModel):
    place: TeamPlace


class PlacesData(BaseModel):
    places: list[TeamPlace]


class RouteData(BaseModel):
    route: Route


class LocationData(Coordinates):
    model_config = ConfigDict(extra="allow")
    accuracy_m: float | None = None
    measured_at: str | None = None


class ScheduleData(BaseModel):
    items: list[dict[str, Any]]
    route: Route | None = None


class MessageData(BaseModel):
    messages: list[dict[str, Any]]


class TeamResponse(BaseModel):
    ok: Literal[True]
    data: dict[str, Any]


RESULT_SCHEMAS = {
    "get_current_location": LocationData,
    "get_saved_places": PlacesData,
    "save_place": PlaceData,
    "analyze_video": PlacesData,
    "search_nearby_places": PlacesData,
    "get_place_details": PlaceData,
    "create_travel_route": RouteData,
    "add_waypoint": RouteData,
    "remove_waypoint": RouteData,
    "get_travel_schedule": ScheduleData,
    "get_pending_messages": MessageData,
}


class TeamTravel:
    def __init__(self, client: httpx.AsyncClient, base_url: str, secret: str, session_id: str):
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.session_id = session_id
        self.places: dict[str, Place] = {}
        self.saved: dict[str, None] = {}
        self.route: Route | None = None
        self.location: Coordinates | None = None
        self.selected_place_id: str | None = None
        self.received_messages: dict[str, dict] = {}
        self.route_notice: dict | None = None
        self.started_at = ""

    def place(self, place_id: str) -> Place:
        try:
            return self.places[place_id]
        except KeyError as error:
            raise TravelError("place_not_found", "이 세션에서 확인된 장소 정보를 찾을 수 없습니다.") from error

    async def invoke(self, name: str, args: Arguments):
        if name not in WRITES:
            return await self.request(name, args.model_dump(mode="json", exclude_none=True))

        place_id = getattr(args, "place_id", None) or getattr(args, "destination_place_id", None)
        place = self.places.get(place_id)
        target = place.name if place else place_id
        summary = f"{target} {WRITES[name]}"
        return ProposedChange(summary, tool_name=name, arguments=args.model_dump(mode="json", exclude_none=True))

    async def apply(self, change: ProposedChange, action_id: str) -> dict:
        if change.tool_name is None or change.arguments is None:
            raise TravelError("invalid_change", "변경 요청을 다시 확인해 주세요.")
        result = await self.request(change.tool_name, change.arguments, action_id)
        return {**result, "summary": change.summary}

    async def request(self, name: str, arguments: dict, action_id: str | None = None) -> dict:
        headers = {"Authorization": "Bearer " + self.secret} if self.secret else {}
        if action_id:
            headers["Idempotency-Key"] = action_id
        try:
            response = await self.client.post(
                self.base_url + "/tools/" + name,
                json={"session_id": self.session_id, "arguments": arguments},
                headers=headers,
                timeout=httpx.Timeout(6),
                follow_redirects=False,
            )
        except httpx.TimeoutException as error:
            raise TravelError("team_timeout", "팀 API 응답 시간이 초과됐습니다.") from error
        except httpx.RequestError as error:
            raise TravelError("team_unavailable", "팀 API에 연결할 수 없습니다.") from error

        if response.status_code in (401, 403):
            raise TravelError("team_unauthorized", "팀 API 인증 설정을 확인해 주세요.")
        if response.status_code == 429 or response.status_code >= 500:
            raise TravelError("team_unavailable", "팀 API를 잠시 사용할 수 없습니다.")
        try:
            if not response.is_success:
                raise TravelError("team_rejected", "팀 API에서 요청을 받아들이지 않았습니다.")
            payload = TeamResponse.model_validate_json(response.content)
            validated = RESULT_SCHEMAS[name].model_validate(payload.data)
        except ValidationError as error:
            raise TravelError("team_invalid_response", "팀 API 응답 형식을 확인해 주세요.") from error

        self.remember(name, arguments, validated)
        if name == "get_pending_messages":
            payload.data["messages"] = [
                *payload.data["messages"],
                *(message for key, message in self.received_messages.items()
                  if all(item.get("message_id") != key for item in payload.data["messages"])),
            ]
        if name == "get_travel_schedule" and self.route_notice:
            payload.data["route_notice"] = self.route_notice
        return payload.data

    def remember(self, name: str, arguments: dict, result: BaseModel):
        if isinstance(result, PlaceData):
            place = result.place
            self.places[place.place_id] = place
            self.selected_place_id = place.place_id
            if name == "save_place":
                self.saved[place.place_id] = None
        if isinstance(result, PlacesData):
            self.places.update((place.place_id, place) for place in result.places)
            if name == "get_saved_places":
                if not arguments:
                    self.saved.clear()
                self.saved.update(dict.fromkeys(place.place_id for place in result.places))
        if isinstance(result, (RouteData, ScheduleData)) and result.route:
            self.route = result.route
        if isinstance(result, LocationData):
            self.location = Coordinates(lat=result.lat, lng=result.lng)
