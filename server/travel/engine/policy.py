"""개발 C 정책 기본값. 코드 분기에 박지 않고 여기서만 읽는다.

출처 표기: [채택] 11장 채택 항목 · [7장] 개발 검토값 · [C제안] 근거 없는 임시값, 팀 합의 필요
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Mapping


@dataclass(frozen=True)
class DwellDefault:
    min: int
    max: int
    basis: str   # 값의 출처


@dataclass(frozen=True)
class Theme:
    """둘러보기 추천 묶음 하나(계약 1.5 Candidate.theme). 맞는 정도(fit)는 업종·태그·실내 여부로 센다.

    fit = 업종 점수 + 맞는 태그 점수의 합 + (실내가 확인되면 indoor_bonus). 0이면 이 묶음 후보가 아니다.
    indoor_bonus가 있는 묶음(실내 나들이)은 실외로 확인된 곳을 받지 않는다. 실내 여부를 모르면 업종으로만 센다."""
    key: str                          # 안쪽 이름(rain·rest·day·sea). 계약에는 title이 나간다
    title: str                        # 화면에 보이는 묶음 제목 = Candidate.theme 값
    categories: Mapping[str, int]     # 업종 → 점수
    tags: Mapping[str, int] = field(default_factory=dict)   # 태그 → 점수
    indoor_bonus: int = 0             # 실내로 확인된 곳에 더하는 점수. 0이 아니면 실외 확인 장소는 뺀다

    def fit(self, category: str | None, tags: list[str], indoor: bool | None) -> int:
        if self.indoor_bonus and indoor is False:
            return 0
        score = self.categories.get(category or "", 0) + sum(self.tags.get(t, 0) for t in set(tags))
        return score + (self.indoor_bonus if self.indoor_bonus and indoor is True else 0)


# [주인·Fable 결정 2026-12-16] 묶음 4개와 화면 순서. 점수는 [임시] 경주 fixture(80곳, 태그·실내 정보 없음)의 업종 기준.
# 3 = 그 묶음의 대표 업종, 2 = 잘 맞음, 1 = 다른 묶음이 모자랄 때 채우는 정도. 같은 점수면 앞 묶음이다.
THEMES: tuple[Theme, ...] = (
    Theme("rain", "비가 오는 오늘, 실내 나들이는 어때요?", {"전시": 3, "문화시설": 3, "쇼핑": 3, "카페": 2, "빵집": 2},
          {"실내": 2, "전시": 1}, indoor_bonus=2),
    Theme("rest", "쉼이 필요한 오늘, 대숲 산책은 어때요?", {"산책": 3, "공원": 3, "카페": 1},
          {"대숲": 3, "숲": 2, "산책": 2, "walking_light": 1, "강변 전망": 1}),
    Theme("day", "당일치기 여행으로 경주는 어때요?", {"관광지": 3, "시장": 2, "식당": 2, "빵집": 1},
          {"역사": 2, "유적": 2, "문화재": 2}),
    Theme("sea", "바다가 보고 싶은 오늘, 동해안은 어때요?", {"해변": 3}, {"바다": 3, "해변": 3, "바다 전망": 3, "해안": 3}),
)


@dataclass(frozen=True)
class TravelPolicy:
    return_margin_min: int = 10               # [채택 C-2] 집 도착 기준 여유
    arrive_margin_min: int = 10               # [계약 1.4] 목적지 도착 기준 여유
    max_candidates: int = 5                   # [명세 FR-08] 묶음 없는 목록. 화면에 내는 상한은 M6(core.shape_candidates, schemas.MAX_CANDIDATES)가 다시 건다
    theme_size: int = 4                       # [주인 결정 2026-12-16] 둘러보기 묶음 하나의 상한(4묶음 × 4 = 최대 16곳)
    themes: tuple[Theme, ...] = THEMES        # 둘러보기 묶음(목적지 없을 때). 화면 표시 순서
    # [Fable 확정] 계약 mood 값(relaxed·food·culture·view) → 맨 앞 묶음 후보. view(경치)=sea, relaxed=rest, food·culture=day.
    # 그 밖의 값과 모르는 값은 맨 앞을 정하지 않는다(rain). mood는 값 하나나 여러 값의 목록이다(계약 1.5.3)
    theme_lead: Mapping[str, str] = field(default_factory=lambda: {
        "view": "sea", "relaxed": "rest", "culture": "day", "food": "day"})
    theme_lead_priority: tuple[str, ...] = ("sea", "rest", "day")   # 여럿이면 view > relaxed > culture·food 순으로 이긴다
    theme_lead_default: str = "rain"          # 분위기가 없거나 맨 앞을 정하지 못할 때 맨 앞 묶음
    discover_radius_m: int = 50_000           # [C제안 임시] 목적지 없을 때 출발 위치에서 찾는 반경(당일치기). 개발 B 확인 필요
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
    suggest_radius_m: int = 30_000            # [C제안] 휴식·교체·근처 후보로 볼 거리(위치·남은 방문지에서의 직선거리)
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

    def theme_lead_for(self, mood: str | Iterable[str] | None = None) -> str:
        """분위기 값들의 집합에서 맨 앞 묶음의 안쪽 이름(rain·rest·day·sea)을 정한다. 값 하나(문자열)도 받는다.

        view 있으면 sea, 아니면 relaxed 있으면 rest, 아니면 culture·food 있으면 day, 그 밖(빈 집합·없음)은 rain."""
        moods = {mood} if isinstance(mood, str) else set(mood or ())
        leads = {self.theme_lead[m] for m in moods if m in self.theme_lead}
        return next((k for k in self.theme_lead_priority if k in leads), self.theme_lead_default)

    def themes_for(self, mood: str | Iterable[str] | None = None) -> tuple[Theme, ...]:
        """분위기에 따른 묶음 순서: theme_lead_for(mood)로 정한 맨 앞 묶음 하나를 앞으로 빼고, 나머지는 기본 순서(themes)대로 붙인다."""
        lead = self.theme_lead_for(mood)
        first = [t for t in self.themes if t.key == lead]
        return (*first, *(t for t in self.themes if t.key != lead))

    def dwell_for(self, category: str | None) -> DwellDefault | None:
        return self.dwell_defaults.get(category) if category else None


DEFAULT_POLICY = TravelPolicy()
