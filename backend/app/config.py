from pathlib import Path
from typing import Literal

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8-sig", extra="ignore"
    )

    openai_api_key: SecretStr = SecretStr("")
    openai_realtime_model: str = Field(default="gpt-realtime-2.1-mini", min_length=1)
    openai_realtime_voice: str = Field(default="marin", min_length=1)
    wake_word: str = Field(default="자비스", min_length=1, max_length=40)
    wake_model_path: Path = Path(".runtime/wake/vosk-model-small-ko-0.22")
    jarvis_travel_api_url: HttpUrl | None = None
    jarvis_travel_api_token: SecretStr = SecretStr("")
    youtube_api_key: SecretStr = SecretStr("")
    kakao_rest_api_key: SecretStr = SecretStr("")
    gemini_api_key: SecretStr = SecretStr("")
    visitkorea_api_key: SecretStr = SecretStr("")  # 공공데이터포털의 한국관광공사 국문 관광정보 인증키
    gilmok_gemini_model: str = Field(default="gemini-3.5-flash-lite", pattern=r"^[a-zA-Z0-9._-]+$")
    gilmok_analysis_model: str = "gpt-5-mini"
    # 현재 장면 분석. 질문 직전 구간을 촘촘히 본 뒤 지금 장소를 못 찾았을 때만 범위를 넓힙니다.
    gilmok_scene_windows_sec: str = Field(default="15,45", pattern=r"^\d{1,3}(,\d{1,3}){0,4}$")
    gilmok_scene_fps: float = Field(default=2.0, gt=0, le=24)
    gilmok_scene_max_calls: int = Field(default=2, ge=1, le=5)
    gilmok_scene_call_timeout_sec: float = Field(default=45, gt=0, le=120)
    # 화면 인식은 몇 초 안에 답하는 것이 목적이라 영상 구간 분석보다 짧게 기다리고 다음 모델로 넘깁니다.
    gilmok_frame_call_timeout_sec: float = Field(default=12, gt=0, le=60)
    # 영상 장소 타임라인: 영상을 열면 구간별로 한 번 읽어 '언제 어디에 있었는지'를 만들어 둡니다.
    gilmok_timeline_auto: bool = True
    gilmok_timeline_chunk_sec: int = Field(default=300, ge=60, le=900)
    gilmok_timeline_fps: float = Field(default=1.0, gt=0, le=2)
    gilmok_timeline_max_sec: int = Field(default=3600, ge=300, le=4 * 3600)
    gilmok_timeline_parallel: int = Field(default=3, ge=1, le=6)
    gilmok_timeline_call_timeout_sec: float = Field(default=90, gt=0, le=300)
    gilmok_scene_budget_sec: float = Field(default=100, gt=0, le=300)
    gilmok_scene_max_tokens: int = Field(default=120_000, ge=1_000)
    # 시각 위치 추론: 자막·간판·말로 장소를 못 찾은 장면에서 풍경·건물·지형만 보고 위치를 추론합니다(호출 1회 추가).
    # 모델을 비워 두면 gilmok_gemini_model을 씁니다. 가격표(video_scene.PRICES)에 없는 모델은 비용을 '추정 불가'로 둡니다.
    gilmok_geo_enabled: bool = True
    gilmok_geo_model: str = Field(default="", pattern=r"^[a-zA-Z0-9._-]*$")
    gilmok_geo_window_sec: int = Field(default=20, ge=3, le=120)
    gilmok_geo_fps: float = Field(default=1.0, gt=0, le=4)
    gilmok_geo_call_timeout_sec: float = Field(default=60, gt=0, le=180)
    # Travel 모드 M7 장소 데이터 계층(providers/). auto는 키가 있으면 live, 없으면 replay(녹화 응답)입니다.
    providers_mode: Literal["auto", "live", "replay", "record"] = "auto"
    providers_fixture_dir: Path = Path("backend/fixtures/providers")
    providers_kakao_daily_limit: int = Field(default=5000, ge=1)
    providers_kakao_minute_limit: int = Field(default=120, ge=1)
    # 카카오모빌리티 자동차 길찾기. 무료 제공량은 하루 10,000건이고 넘으면 건당 요금이 붙어 낮게 잡아 둡니다.
    providers_kakao_navi_daily_limit: int = Field(default=1000, ge=1)
    providers_kakao_navi_minute_limit: int = Field(default=120, ge=1)
    # 한국관광공사 TourAPI. 적재할 때만 부릅니다. 개발계정의 하루 한도(1,000회로 안내됨)보다 낮게 잡아 둡니다.
    providers_visitkorea_daily_limit: int = Field(default=900, ge=1)
    providers_visitkorea_minute_limit: int = Field(default=60, ge=1)
    tour_places_path: Path = Path("backend/data/tour_places.json")
    preloaded_places_path: Path = Path("backend/data/preloaded_places.json")
    team_survey_path: Path = Path("backend/data/team_survey.json")  # 데모 지역 실사 팀 확인값(영업시간·주차)
    # Travel 모드 M3 영상·찜. 자동 확정 기준은 S3 실험 뒤 확정합니다(지금 값은 임시).
    video_auto_min_match: float = Field(default=0.8, gt=0, le=1)
    video_auto_min_clues: int = Field(default=2, ge=1, le=3)
    video_preloaded_only: bool = False
    video_max_upload_mb: int = Field(default=200, ge=1)
    # 영상 읽기: 이보다 긴 영상은 구간으로 나눠 동시에 읽고(저해상도), video_max_sec 뒤는 읽지 않습니다(비용 상한).
    video_chunk_sec: int = Field(default=300, ge=60, le=900)
    video_max_sec: int = Field(default=1800, ge=60, le=4 * 3600)
    video_parallel: int = Field(default=3, ge=1, le=6)
    video_fps: float = Field(default=1.0, gt=0, le=2)
    # 길목 '영상 속 장소 찾기'의 분석 방식. live: 영상을 직접 분석(기본) / precomputed: 검수된 콘텐츠 DB만(대비책) /
    # hybrid: DB에 없을 때만 영상 분석 / public_info: 기존 방식(공개 제목·웹 정보 검색)
    video_analysis_mode: Literal["precomputed", "live", "hybrid", "public_info"] = "live"
    content_db_dir: Path = Path("content_db")
    experiment_log_dir: Path = Path("experiments/results")
    # 영상에서 찜한 장소. 개인 기록이라 저장소에 올리지 않는 .runtime에 둡니다.
    gilmok_wishlist_path: Path = Path(".runtime/gilmok/wishlist.json")
    # AI가 찾은 장면을 사용자가 고치거나 뺀 기록. AI 원본 분석과 따로 둡니다.
    gilmok_scene_edits_path: Path = Path(".runtime/gilmok/scene_edits.json")
    # 찜한 곳의 실제 우회 시간을 구할 귀갓길 기준(장소 이름이나 주소). 시연 시나리오의 집에는 좌표가 없어서,
    # 두물머리에서 시나리오와 비슷하게 33분쯤 걸리는 공개 장소를 집의 기본값으로 둡니다.
    gilmok_trip_origin: str = Field(default="두물머리", min_length=1, max_length=40)
    gilmok_home: str = Field(default="송파구청", min_length=1, max_length=40)

    @field_validator("jarvis_travel_api_url", mode="before")
    @classmethod
    def blank_team_url(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def wake_model_directory(self) -> Path:
        return PROJECT_ROOT / self.wake_model_path

    def project_path(self, path: Path) -> Path:
        return path if path.is_absolute() else PROJECT_ROOT / path

    @property
    def scene_windows(self) -> list[int]:
        return sorted({int(value) for value in self.gilmok_scene_windows_sec.split(",") if int(value) > 0}) or [10]

    @property
    def geo_model(self) -> str:
        return self.gilmok_geo_model or self.gilmok_gemini_model

    @property
    def gemini_configured(self) -> bool:
        return bool(self.gemini_api_key.get_secret_value().strip())

    @property
    def api_key_configured(self) -> bool:
        return bool(self.openai_api_key.get_secret_value().strip())
