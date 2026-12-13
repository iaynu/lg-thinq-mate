"""M7 장소 데이터 계층 어댑터 인터페이스. 소비자인 개발 C가 정하고 개발 B가 구현한다(K-02, 13-6).

규칙
- M3·M4·M5는 외부 API를 이 인터페이스로만 부른다. 키·호출 한도·'place_id만 저장'은 구현체가 지킨다.
- 실패는 ProviderError로 올린다. '0건'은 빈 목록이고 실패가 아니다. 실패를 0분·0km로 바꾸지 않는다.
- 결과마다 source와 fetched_at(실제 조회 시각)을 단다. 판단 기준 시각(시연 시각)과 섞지 않는다(R-10).
- 키·인증 헤더는 예외 메시지·repr·로그에 넣지 않는다.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional, Protocol

from pydantic import AwareDatetime, BaseModel, Field

from ..engine.road import RoadPath
from ..engine.schemas import FactSource, GeoPoint, PlaceInfo, WeatherSlot

ErrorKind = Literal["timeout", "network", "http", "quota", "auth", "invalid_response", "not_supported"]


class ProviderError(Exception):
    def __init__(self, kind: ErrorKind, detail: str = ""):
        super().__init__(f"{kind}:{detail}" if detail else kind)
        self.kind, self.detail = kind, detail


class Area(BaseModel):
    """검색 영역. 원(center+radius_m) 또는 경로 주변(path+buffer_m) 중 하나."""
    center: Optional[GeoPoint] = None
    radius_m: Optional[int] = None
    path: list[GeoPoint] = Field(default_factory=list)
    buffer_m: Optional[int] = None


class PlaceHit(BaseModel):
    place: PlaceInfo
    distance_m: Optional[float] = None   # 영역 기준점과의 거리
    source: FactSource = "api"
    fetched_at: Optional[AwareDatetime] = None


class RouteCell(BaseModel):
    seconds: Optional[int] = None
    meters: Optional[int] = None
    error: Optional[ErrorKind] = None    # 이 칸만 실패. 다른 칸은 유효


class RouteMatrix(BaseModel):
    points: list[GeoPoint]
    cells: list[list[RouteCell]]      # cells[i][j]: points[i] → points[j]
    depart_at: Optional[AwareDatetime] = None   # 교통 기준 출발 시각(지원 시). None이면 조회 시점 교통
    source: FactSource = "api"
    fetched_at: Optional[AwareDatetime] = None


class PreloadedPlace(BaseModel):
    """C-11 사전 적재 장소. 화면·음성에서 '미리 등록된 장소'로 밝힌다."""
    video_id: str
    place: PlaceInfo
    appears_at_s: Optional[float] = None
    registered_by: str
    confirmed_on: str   # YYYY-MM-DD


class PlacesProvider(Protocol):
    def search_places(self, query: str, area: Area) -> list[PlaceHit]: ...


class RoutesProvider(Protocol):
    def route_matrix(self, points: list[GeoPoint], depart_at: datetime | None = None) -> RouteMatrix: ...

    def route_path(self, points: list[GeoPoint], depart_at: datetime | None = None) -> RoadPath:
        """points를 차례로 지나는 도로 좌표선과 구간별 속도. 첫 점은 주행 중 GPS 좌표일 수 있다(X16·X17).
        지도 표시와 주행 시뮬레이션이 같은 좌표선을 쓴다. 실패는 ProviderError."""
        ...


class WeatherProvider(Protocol):
    def weather(self, area: GeoPoint, t: datetime) -> WeatherSlot: ...


class PreloadedProvider(Protocol):
    def preloaded(self, video_id: str) -> list[PreloadedPlace]: ...


class Providers(PlacesProvider, RoutesProvider, WeatherProvider, PreloadedProvider, Protocol):
    """M7이 한 객체로 제공하는 묶음."""
