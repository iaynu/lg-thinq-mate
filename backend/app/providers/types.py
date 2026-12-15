"""M7 장소 데이터 계층이 돌려주는 값의 모양(초안).

함수 이름과 반환 모양은 소비자인 개발 C가 정합니다(13-6 보완 5). 이 파일은 0일차 회의에 들고 갈 개발 B의 초안이고,
확정되면 schemas.py(개발 A 관리)로 옮깁니다.

이 계층은 바깥에서 받은 값을 그대로 건넬 뿐, 순위·조건 판정·시각 계산은 하지 않습니다.
"""
import math
import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProviderError(Exception):
    """바깥 서비스에서 값을 받지 못했습니다. 값을 지어내지 않고 이 오류를 올립니다."""


class ProviderUnavailable(ProviderError):
    """키가 없거나, 녹화 응답이 없거나, 아직 연결하지 않은 서비스입니다."""


class ProviderQuotaExceeded(ProviderError):
    """우리 쪽에서 정한 호출 한도를 넘었습니다."""


class Point(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


def distance_m(a, b) -> float:
    """lat·lng가 있는 두 값 사이의 직선거리(m)."""
    lat1, lat2 = math.radians(a.lat), math.radians(b.lat)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(b.lng - a.lng) / 2) ** 2
    return 6_371_000 * 2 * math.asin(math.sqrt(h))


class Area(Point):
    """검색 범위. 중심 좌표와 반경(m)입니다."""
    radius_m: int = Field(default=5000, ge=1, le=20000)
    label: str = Field(default="", max_length=40)  # "양평군"처럼 검색어 앞에 붙일 지역 이름


class PlaceHit(BaseModel):
    """장소 검색 결과 한 건. 요청할 때마다 새로 받는 값이며 저장하지 않습니다(place_id만 저장, K-02·R-11)."""
    model_config = ConfigDict(extra="forbid")
    place_id: str
    name: str
    category: str = ""
    address: str = ""
    lat: float
    lng: float
    provider: Literal["kakao", "fixture"]
    fetched_at: datetime


class Location(BaseModel):
    """목적지 말("양평 쪽으로")을 좌표로 바꾼 후보 하나(C-12). 지역·주소면 place_id가 없습니다.

    후보가 여럿이면 고르지 않고 모두 돌려줍니다. 되묻기는 개발 A(M2), 반경·경로 주변 범위 계산은 개발 C(M5)가 합니다.
    """
    model_config = ConfigDict(extra="forbid")
    kind: Literal["region", "address", "place"]
    name: str
    address: str = ""
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    place_id: str | None = None
    provider: Literal["kakao", "fixture"]
    fetched_at: datetime


# 목적지 주변 여행지 종류(C-12). 카카오 카테고리 코드로 바꾸는 표는 kakao.py에 있습니다.
NearbyKind = Literal["attraction", "culture", "cafe", "food"]
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
HOURS = re.compile(r"^([01]\d|2[0-4]):[0-5]\d-([01]\d|2[0-4]):[0-5]\d$")


class TeamFact(BaseModel):
    """데모 지역 실사 팀 확인값(개정안 5장 9번). 팀이 직접 확인한 영업시간·주차입니다.

    API 조회값과 섞지 않도록 source는 항상 team_survey이고 확인 날짜를 함께 냅니다.
    hours에 없는 요일은 '모름', None은 '휴무'입니다. 영업 중인지 판정하는 일은 개발 C(M4)가 합니다.
    """
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    place_id: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=80)
    hours: dict[Weekday, str | None] = Field(default_factory=dict)  # "10:00-18:00", 자정 넘김은 "18:00-02:00"
    parking: Literal["free", "paid", "none", "unknown"] = "unknown"
    note: str = Field(default="", max_length=120)
    verified_by: str = Field(min_length=1, max_length=40)
    verified_on: date
    source: Literal["team_survey"] = "team_survey"

    @field_validator("hours")
    @classmethod
    def hours_shape(cls, value: dict) -> dict:
        for day, span in value.items():
            if span is not None and not HOURS.match(span):
                raise ValueError(f"{day}: 영업시간은 'HH:MM-HH:MM' 모양이어야 합니다")
        return value


# 관광공사 사진의 저작권 유형. 모두 출처 표시가 필요하고, Type3·Type8은 자르기·합성 같은 변경이 금지됩니다. Type6·Type8은 AI 표시가 붙은 유형입니다.
TOUR_IMAGE_LICENSES = ("Type1", "Type3", "Type6", "Type8")
TourKind = Literal["attraction", "culture", "leports", "shopping", "food"]


class TourPlace(BaseModel):
    """한국관광공사 장소 한 곳. 관광공사 값은 저장할 수 있고, 카카오와 이은 결과는 place_id만 남깁니다.

    link: unchecked 아직 대조 안 함 / linked 같은 카카오 장소를 찾음 / unsure 비슷한 곳만 있어 잇지 않음 / none 없음
    """
    model_config = ConfigDict(extra="forbid")
    content_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    kind: TourKind
    address: str = ""
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    image_url: str = ""
    image_license: Literal["", "Type1", "Type3", "Type6", "Type8"] = ""
    modified_at: date  # 관광공사가 이 장소를 마지막으로 고친 날
    source: Literal["visitkorea"] = "visitkorea"
    link: Literal["unchecked", "linked", "unsure", "none"] = "unchecked"
    place_id: str | None = None
    maybe_place_ids: list[str] = Field(default_factory=list)
    reviewed: bool = False  # 사람이 확인표에서 정한 결과. 다시 대조해도 바꾸지 않습니다.


class TourRegion(BaseModel):
    """적재한 시·군·구 하나."""
    model_config = ConfigDict(extra="forbid")
    region: str  # "경기도 양평군"
    loaded_at: datetime  # 적재 기준 시각
    total: int  # 관광공사가 알려 준 전체 건수(쓰지 않는 종류 포함)
    places: list[TourPlace]


class StoredPlaceRef(BaseModel):
    """저장해도 되는 값만 남긴 것입니다."""
    model_config = ConfigDict(extra="forbid")
    place_id: str
    provider: str
    fetched_at: datetime


class RouteMatrix(BaseModel):
    """points[i] → points[j] 이동 시간(초)과 거리(m). 받지 못한 칸은 None입니다."""
    model_config = ConfigDict(extra="forbid")
    points: list[Point]
    durations_sec: list[list[int | None]]
    distances_m: list[list[int | None]]
    provider: str
    fetched_at: datetime


class Route(BaseModel):
    """자동차 길찾기 한 건. 경유지가 있으면 legs_sec가 [출발지→경유지, 경유지→도착지]입니다. 조회한 순간의 교통 기준이며 저장하지 않습니다."""
    model_config = ConfigDict(extra="forbid")
    duration_sec: int = Field(ge=0)
    distance_m: int = Field(ge=0)
    legs_sec: list[int]
    provider: str
    fetched_at: datetime


class WeatherReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    area: Area
    t: datetime
    condition: Literal["clear", "cloudy", "rain", "snow", "unknown"]
    precip_prob: float | None = Field(default=None, ge=0, le=1)
    temp_c: float | None = None
    provider: str
    fetched_at: datetime


class PreloadedPlace(BaseModel):
    """사전 적재 장소(C-11). 팀이 영상을 직접 보고 등록한 값이라 좌표를 저장해도 됩니다."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    video_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=2, max_length=80)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    t_start: float = Field(ge=0)  # 영상 속 등장 시점(초)
    t_end: float = Field(ge=0)
    registered_by: str = Field(min_length=1, max_length=40)
    verified_on: date
    place_id: str | None = None
    category: str = ""
