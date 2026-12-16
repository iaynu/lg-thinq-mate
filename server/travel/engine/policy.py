"""개발 C 정책 기본값. 코드 분기에 박지 않고 여기서만 읽는다.

출처 표기: [채택] 11장 채택 항목 · [7장] 개발 검토값 · [C제안] 근거 없는 임시값, 팀 합의 필요
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping


@dataclass(frozen=True)
class DwellDefault:
    min: int
    max: int
    basis: str   # 값의 출처


@dataclass(frozen=True)
class TravelPolicy:
    return_margin_min: int = 10               # [채택 C-2] 집 도착 기준 여유
    arrive_margin_min: int = 10               # [계약 1.4] 목적지 도착 기준 여유
    max_candidates: int = 5                   # [명세 FR-08]
    suggest_min_interval_min: int = 10        # [7장] 선제 제안 최소 간격 초기값
    provider_timeout_s: float = 2.0           # [Owner 승인] 주행 중 외부 조회 한 번의 제한 시간(협의 문서 5절 M7 1~2초)
    tool_timeout_s: float = 4.0               # [계약 3절] 에이전트 도구 호출 하나의 전체 상한. 실측 전 임시값
    destination_radius_m: int = 10_000        # [C-12 초안] 목적지 반경
    corridor_detour_min: int = 5              # [C-12 초안] 경로 주변 우회 한도
    corridor_buffer_m: int = 5_000            # [C가정] 경로 주변 검색 폭. 우회 한도로 다시 거른다
    suggest_min_lead_s: int = 120             # [C가정] 분기까지 이보다 적게 남으면 선제 제안하지 않음(길목 approach)
    rain_precip_prob: int = 60                # [C제안] 방문 시간대 강수확률 이상이면 실외 장소 위반
    weather_match_radius_m: int = 20_000      # [C제안] 예보 지점과 장소의 최대 거리
    max_course_stops: int = 4                 # [C-3] 코스 장소 수 상한. 이보다 많으면 받은 순서만 계산
    rest_dwell: tuple[int, int] = (15, 30)    # [C제안] 휴식 요청으로 넣는 방문의 체류
    rest_categories: tuple[str, ...] = ("카페",)   # [C제안] 휴식 대안으로 찾는 업종
    replace_tries: int = 5                    # [C제안] 대체 장소로 시도할 후보 수
    dwell_defaults: Mapping[str, DwellDefault] = field(default_factory=lambda: {
        "카페": DwellDefault(30, 60, "[C제안] 임시"),
        "빵집": DwellDefault(10, 20, "[C제안] 임시"),
        "전시": DwellDefault(60, 90, "[C제안] 임시"),
        "산책": DwellDefault(40, 70, "[C제안] 임시"),
        "공원": DwellDefault(40, 70, "[C제안] 임시"),
        "해변": DwellDefault(60, 90, "[C제안] 임시"),
        "식당": DwellDefault(50, 80, "[C제안] 임시"),
        "마트": DwellDefault(8, 15, "[길목 목업]"),
        "시장": DwellDefault(30, 60, "[C제안] 임시"),
        "관광지": DwellDefault(60, 90, "[임시] 주인 결정 2026-12-16, 시연 뒤 조정"),
        "문화시설": DwellDefault(40, 60, "[임시] 주인 결정 2026-12-16, 시연 뒤 조정"),
        "레포츠": DwellDefault(60, 120, "[임시] 주인 결정 2026-12-16, 시연 뒤 조정"),
        "쇼핑": DwellDefault(30, 60, "[임시] 주인 결정 2026-12-16, 시연 뒤 조정"),
    })

    def dwell_for(self, category: str | None) -> DwellDefault | None:
        return self.dwell_defaults.get(category) if category else None


DEFAULT_POLICY = TravelPolicy()
