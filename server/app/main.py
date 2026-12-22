"""M6 코어 백엔드 뼈대. 개정안 4-4의 REST API를 schemas.py 모델로 선언하고 고정 데이터를 돌려준다.

여행·조건 원장·후보 목록 버전·일정·변경안·턴은 app/core.py가 메모리 저장소(app/store.py)에 보관하고
버전 검사·멱등·승인 게이트·턴 취소를 한다. 추천 후보와 코스 내용은 stubs.load로 가져온 M4·M5가 계산한다
(기본은 stub의 고정 데이터, STUB_MODE=m3,m7이면 개발 C의 실제 엔진).
영상·장소·기억·지표·평가 API는 아직 고정 데이터만 돌려준다.
실행: server/ 에서 `uvicorn app.main:app --reload`. 워커는 1개만 쓴다(--workers를 주지 않는다): 상태가 프로세스 메모리에 있다.
"""

import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Any, Dict, List, Optional, Sequence, Set

from fastapi import Body, FastAPI, Form, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException

import stubs
from app import clock, prep, ws
from app.prep import PREP_QUESTIONS  # noqa: F401 (테스트가 여기서 가져온다)
from app.core import Core, engine_stats, fingerprint, llm_stats, shutdown_engine_pool
from nlu.llm import status as nlu_llm_status
from app.pipeline import Pipeline
from app.errors import ApiError, error_response
from app.events import bus
from app.fixtures import load
from app.metrics import store
from app.store import MemoryStore
from app.middleware import ContractMiddleware
from stt import config as stt_config, engine as stt_engine, wav as stt_wav
from stt.service import SttService
from app import core as core_module
from tts import config as tts_config, pregen as tts_pregen
from tts.service import TtsService
from schemas import (
    CONTRACT_VERSION,
    AskRequest,
    AskResult,
    DepartRequest,
    ProposalRevise,
    Candidate,
    ConditionLedger,
    ConditionPatch,
    ContentCreate,
    DecisionResult,
    DemoClock,
    DemoInject,
    DemoInjectResult,
    DestinationResult,
    DestinationSet,
    DeviceLogAck,
    DeviceLogBatch,
    ErrorCode,
    ErrorResponse,
    EvalTextTurn,
    ExtractedPlace,
    Intent,
    Itinerary,
    ItineraryApprove,
    ItineraryCreate,
    MemoryCreate,
    MemoryItem,
    MemoryList,
    MemoryUpdate,
    MetricEventList,
    MetricsSummary,
    ModeChange,
    ModeChangeResult,
    PlaceConfirm,
    PlaceList,
    PlaceSearchResult,
    ProposalDecision,
    ProposalResult,
    RecommendRequest,
    RecommendResponse,
    RevertRequest,
    SavedContent,
    SessionSnapshot,
    SessionState,
    SttResult,
    Trip,
    TripCreate,
    TripEnd,
    TripSummary,
    Turn,
    TurnCancel,
    TurnCreate,
    TurnReply,
    TurnResult,
)

def cors_origins() -> List[str]:
    """CORS_ALLOW_ORIGINS(쉼표로 구분한 출처)에 적은 출처를 localhost 외에 더 허용한다. 비우면 localhost만."""
    return [o.strip().rstrip("/") for o in os.environ.get("CORS_ALLOW_ORIGINS", "").split(",") if o.strip()]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 시연 시나리오 프로필(TRAVEL_DEMO_SCENARIO=script|spec): 아래 값을 읽기 전에 기존 환경 변수를 한 번 채운다.
    # 없으면 아무것도 하지 않는다. 이미 다른 값이 있으면 시작에 실패한다(app/scenario.py).
    from app import scenario
    line = scenario.apply()
    if line:
        logging.getLogger("app.scenario").warning(line)
        if "m5" in stubs.stubbed():  # 프로필의 지역 파일·시연 시계는 실제 M5만 읽는다(stub이면 고정 응답, 시계 주입 409)
            logging.getLogger("app.scenario").warning(
                "시연 시나리오(%s)가 켜졌지만 M5가 stub입니다(STUB_MODE): 프로필의 지역 파일·시연 시계를 쓰지 않습니다",
                scenario.name())
    if {"m4", "m5", "m7"} - stubs.stubbed():  # 실제 엔진을 쓸 때만. 지역 파일(TRAVEL_FIXTURE)이 잘못됐으면 시작에 실패한다
        from travel.providers import check_fixture

        from travel import demo_env as _startup_env

        with _startup_env.request_side(""):  # 서버 시작 점검은 요청 밖 읽기가 아니다(기본 쪽)
            check_fixture()
            if "m5" not in stubs.stubbed():  # 지역 파일의 시연 선택 칸(머무는 분·대기 분·비 시간대)도 읽어 본다
                from planner import region_extra

                region_extra.check()
        from travel import demo_env  # 통합 시연: 덧씌우는 시나리오의 지역 파일도 시작 때 읽어 본다

        for prefix, values in scenario._active_overlays.items():
            with demo_env.request_side(prefix, values):
                check_fixture()
                if "m5" not in stubs.stubbed():
                    region_extra.check()
    # LLM(nlu.llm): LLM_ENABLED이고 ANTHROPIC_API_KEY가 있을 때만 클라이언트를 하나 만든다. 로그는 "LLM 꺼짐"/"LLM 켜짐, 모델, 출력 설정"(LLM_OUTPUT_MODE).
    # 켜졌으면 뒤에서 예열 호출을 한 번 한다(시작을 막지 않는다. 실패해도 서버는 그대로 뜬다).
    # 클라이언트는 이것 하나를 꺼질 때까지 쓴다. LLM_KEEPWARM이 참이면 쉬는 동안 연결을 데운다(실패는 버린다).
    # 키 상태 요약 한 줄(이름별 설정됨/없음, 값은 싣지 않는다). 빠진 키를 시작 로그에서 바로 보게 한다
    from app import envfile
    logging.getLogger("app.keys").warning(envfile.status())
    from nlu import llm as nlu_llm
    nlu_llm.start()
    if nlu_llm.state().enabled:  # 실제로 쓰는 제한 시간 한 줄(환경 변수로 바꿨으면 그 값, M2 한도에 맞춰 줄인 값)
        from app.pipeline import M2_TIMEOUT_S
        logging.getLogger("nlu.llm").warning(nlu_llm.limits_text(M2_TIMEOUT_S))
    nlu_llm.start_warm_up()
    nlu_llm.start_keep_warm()
    # 서버 TTS: 미리 만든 고정 소리(TTS_PREGEN_DIR)를 메모리에 올린다. 엔진은 부르지 않는다. 로그는 올린 수·없는 수만.
    tts_pregen.load(tts_service, tts_config.pregen_dir(), tts_config.pregen_texts())
    yield
    await nlu_llm.stop()  # 예열·데우기를 멈추고 연결을 닫는다
    # 서버 종료 때 엔진 전용 스레드 풀을 정리한다(줄 선 계산은 취소, 도는 스레드는 기다리지 않는다).
    shutdown_engine_pool()
    stt_engine.close_idle()


app = FastAPI(
    title="Travel Mate Core API",
    lifespan=lifespan,
    version=CONTRACT_VERSION,
    responses={code: {"model": ErrorResponse} for code in (404, 409, 422, 429, 500, 503)},
)
app.add_middleware(ContractMiddleware)


class ScenarioPrefixMiddleware:
    """통합 시연(TRAVEL_DEMO_SCENARIO=unified): 경로가 /spec으로 시작하면 앞부분을 떼고, 그 요청(HTTP·WebSocket) 동안 명세
    시연 값을 덧씌운다(app/scenario.py overlay_for, travel/demo_env.py). 다른 프로필에서는 아무것도 하지 않는다."""

    def __init__(self, inner):
        self.app = inner

    async def __call__(self, scope, receive, send):
        from app import scenario
        from travel import demo_env

        if scope["type"] not in ("http", "websocket") or not scenario.unified_active():
            await self.app(scope, receive, send)
            return
        found = scenario.overlay_for(scope.get("path", ""))
        if found is None:  # 기본 쪽(216곳): os.environ 그대로, 쪽만 정한다
            with demo_env.request_side(""):
                await self.app(scope, receive, send)
            return
        prefix, values = found
        path = scope["path"][len(prefix):] or "/"
        scope = {**scope, "path": path, "raw_path": path.encode("utf-8")}
        with demo_env.request_side(prefix, values):
            await self.app(scope, receive, send)


app.add_middleware(ScenarioPrefixMiddleware)
# 화면을 다른 포트의 개발 서버에서 띄워도 부를 수 있게 localhost 출처를 허용하고, 배포 화면 출처는 환경변수 CORS_ALLOW_ORIGINS로 더한다.
# 마지막에 더해 가장 바깥에 둔다: 500 응답에도 CORS 헤더가 붙고, 사전 요청(OPTIONS)은 지표에 남지 않는다.
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["contract_version"],
)
app.include_router(ws.router)

state = MemoryStore()
core = Core(state, bus, store)
pipeline = Pipeline(core)
stt_service = SttService(core.stt_hint_places, store.add)


def _stt_link(session_id: str, stt_id: str):
    """STT가 꺼져 있으면(STT_ENGINE 비움) 잇지 않는다(1.5.2와 같이 단말 글, 지표 없음)."""
    return stt_service.link(session_id, stt_id) if stt_config.engine() else None


core.stt_link = _stt_link

# 서버 TTS(docs/iaynu/tts-server-design.md). TTS_ENGINE이 비었으면(기본) speech_id는 늘 None이고 GET /v1/speech는 404다.
tts_service = TtsService()
core.speech_for = tts_service.speech_for
core_module.speech_cached = tts_service.cached
core_module.speech_start = tts_service.start_for


# --- 오류 ------------------------------------------------------------------


def _fail(request: Request, code: ErrorCode, message: str, request_id=None, current_version=None):
    request.state.error_code = code.value
    return error_response(code, message, request_id, current_version)


@app.exception_handler(ApiError)
async def on_api_error(request: Request, exc: ApiError):
    return _fail(request, exc.code, exc.message, exc.request_id, exc.current_version)


@app.exception_handler(RequestValidationError)
async def on_validation_error(request: Request, exc: RequestValidationError):
    body = exc.body if isinstance(exc.body, dict) else {}
    request_id = body.get("request_id")
    fields = ", ".join(
        "{}: {}".format(".".join(str(p) for p in e["loc"]), e["msg"]) for e in exc.errors()
    )
    return _fail(
        request,
        ErrorCode.VALIDATION_ERROR,
        fields,
        request_id if isinstance(request_id, str) else None,
    )


@app.exception_handler(HTTPException)
async def on_http_error(request: Request, exc: HTTPException):
    # 없는 경로·메서드(404·405)와 본문 파싱 실패(400). 상태 코드는 오류 코드 표를 따른다.
    code = ErrorCode.NOT_FOUND if exc.status_code in (404, 405) else ErrorCode.VALIDATION_ERROR
    return _fail(request, code, str(exc.detail))


# --- 영상·장소 --------------------------------------------------------------


class ContentUpload(ContentCreate):
    """multipart 폼 전체. 파일과 ContentCreate를 따로 받으면 422가 나서 상속으로 합친다."""

    file: UploadFile


@app.post("/v1/contents", response_model=SavedContent)
async def create_content(request: Request, body: Annotated[ContentUpload, Form(media_type="multipart/form-data")]):
    request.state.request_id = body.request_id
    # 파일은 저장하지 않는다(M3·저장소 연결 전).
    return load(
        "content",
        SavedContent,
        file_ref=body.file.filename or "upload",
        title=body.title,
        source_url=body.source_url,
        job={"status": "queued"},
    )


@app.get("/v1/contents/{content_id}", response_model=SavedContent)
async def get_content(content_id: str):
    return load("content", SavedContent, id=content_id)


@app.get("/v1/places", response_model=PlaceList)
async def list_places():
    return PlaceList(places=[load("place", ExtractedPlace)])


@app.get("/v1/places/search", response_model=PlaceSearchResult)
async def search_places(q: str = Query(min_length=1, max_length=40),
                        limit: int = Query(default=20, ge=1, le=50)):
    """장소 검색(1.6.7, 읽기만): 지금 지역 파일 안에서 지역 이름·장소 이름·업종·주소로 찾는다(travel/place_search.py)."""
    from travel import place_search  # 실제 장소 파일을 읽는다(STUB_MODE와 상관없다)

    if not q.strip():
        raise ApiError(ErrorCode.VALIDATION_ERROR, "검색어가 비어 있습니다")
    return place_search.search(q, limit)


@app.post("/v1/places/{place_id}/confirm", response_model=ExtractedPlace)
async def confirm_place(place_id: str, body: PlaceConfirm):
    overrides = {
        "id": place_id,
        "status": "user_confirmed" if body.decision == "confirm" else "rejected",
        "method": "user_confirm",
    }
    if body.place_id:
        overrides["place_id"] = body.place_id
    return load("place", ExtractedPlace, **overrides)


@app.delete("/v1/places/{place_id}", status_code=204, response_class=Response)
async def delete_place(place_id: str):
    return Response(status_code=204)


# --- 여행·조건·추천 ---------------------------------------------------------


@app.post("/v1/trips", response_model=Trip)
async def create_trip(body: TripCreate):
    return core.create_trip(body)


@app.post("/v1/trips/{trip_id}/preview", include_in_schema=False)
def preview_courses(trip_id: str, body: Any = Body(...)):
    """Compare up to three drafts without opening proposals or changing course_drafted.
    body는 방문지 묶음 목록이거나 {groups, roads}다. roads가 있으면 먼저 구간표에 기록한 뒤 계산한다.
    자동으로 묶은 코스라 너무 먼 곳·귀가를 넘기는 곳은 묶음에서 뺀다(app/course_fit.py). 뺀 결과는 order로 돌려준다."""
    if isinstance(body, dict):
        groups = body.get("groups")
        if body.get("roads"):
            _record_roads(trip_id, body["roads"])
    else:
        groups = body
    if not isinstance(groups, list) or any(not isinstance(g, list) or not all(isinstance(i, str) for i in g) for g in groups):
        raise HTTPException(422, "코스 묶음 형식이 올바르지 않습니다.")
    from planner import Call
    from app import course_fit
    from app.errors import ApiError
    from math import ceil

    if len(groups) > 3 or any(not 1 <= len(g) <= 4 or len(set(g)) != len(g) for g in groups):
        raise HTTPException(422, "코스는 최대 3개, 방문지는 코스당 1~4곳입니다.")
    call = Call(core.get_ledger(trip_id))
    from planner.adjustments import alternatives, calculate
    options = body if isinstance(body, dict) else {}
    if "alternatives" in options:
        pool = options["alternatives"]
        if (len(groups) != 1 or not isinstance(pool, list) or len(pool) > 216
                or not all(isinstance(i, str) and i in call.places for i in pool)):
            raise HTTPException(422, "대안 후보 목록을 확인하세요.")
        return alternatives(call, groups[0], list(dict.fromkeys(pool)))
    travel = core.candidate_travel(trip_id)
    # 대안 검증(trim·fixed)은 고른 순서 그대로 계산한다. 그 밖의 자동 코스는 먼 곳·귀가를 넘기는 곳을 뺀다(course_fit)
    as_is = options.get("trim") is True or options.get("fixed") is True

    def plan_of(ids):
        return calculate(call, ids, trim=options.get("trim") is True, fixed=options.get("fixed") is True)

    results = []
    for group in groups:
        try:
            with call.errors():
                plan = plan_of(group) if as_is else course_fit.fitted_plan(group, travel, plan_of)
                if not plan.return_eta:
                    results.append(None)
                    continue
                elapsed = plan.return_eta - call.snapshot.now
                dwell = sum((s.depart - s.arrive).total_seconds() for s in plan.stops)
                deadline = next((c for c in plan.checks if c.key == "return_by"), None)
                day = (plan.return_eta.date() - call.snapshot.now.date()).days
                results.append(dict(order=[s.place_id for s in plan.stops], stay=round(dwell/60),
                                    return_day=day, return_at=plan.return_eta.isoformat(),
                                    return_state=deadline.state if deadline else None,
                                    late_min=max(0, -deadline.slack_min) if deadline and deadline.slack_min is not None else None,
                                    drive=ceil((elapsed.total_seconds()-dwell)/60),
                                    eta=plan.return_eta.strftime("%H:%M"),
                                    warnings=sorted({c.key for c in plan.checks if c.state=="violated"}),
                                    unknown=any(c.state=="unknown" for c in plan.checks)))
        except ApiError:
            results.append(None)
    return results


def _record_roads(trip_id: str, legs: list) -> int:
    """실도로 구간 시간 기록(시연). 지도에서 받은 구간 시간(초)·거리(m)를 이 여행의 구간표에 써서
    코스 비교·확정·ETA가 같은 숫자를 쓰게 한다. 장소는 place_id 또는 "home"으로만 받는다."""
    from fastapi import HTTPException
    from travel.context import contexts

    if not isinstance(legs, list) or len(legs) > 16 or any(not isinstance(g, dict) for g in legs):
        raise HTTPException(422, "구간은 16개까지, 각 구간은 객체여야 합니다.")
    ctx = contexts.get(trip_id)
    fx = ctx.providers

    def point(ref):
        if ref == "home":
            return ctx.home
        place = ctx.places.get(ref) if isinstance(ref, str) else None
        if place is None:
            raise HTTPException(422, "알 수 없는 장소입니다.")
        return place.location

    pairs = []
    for leg in legs:
        seconds, meters = leg.get("seconds"), leg.get("meters")
        if not (isinstance(seconds, (int, float)) and isinstance(meters, (int, float))
                and 0 < seconds < 86400 and 0 < meters < 2_000_000):
            raise HTTPException(422, "구간 시간·거리가 올바르지 않습니다.")
        pairs.append((f"{fx._key(point(leg.get('from')))}>{fx._key(point(leg.get('to')))}", int(seconds), int(meters)))
    for pair, seconds, meters in pairs:
        fx._legs._recorded[pair] = {"s": seconds, "m": meters}
    return len(pairs)


@app.get("/v1/trips/{trip_id}/conditions", response_model=ConditionLedger)
async def get_conditions(trip_id: str):
    return core.get_ledger(trip_id)


@app.patch("/v1/trips/{trip_id}/conditions", response_model=ConditionLedger)
async def patch_conditions(trip_id: str, body: ConditionPatch):
    return core.patch_conditions(trip_id, body)


@app.post("/v1/trips/{trip_id}/recommend", response_model=RecommendResponse)
async def recommend(trip_id: str, body: RecommendRequest):
    # 상한(묶음 없는 목록 5곳, 둘러보기 묶음 4개×4곳)보다 적어도 오류가 아니라 shortage=true(R-16).
    include = tuple(body.include_place_ids or ())  # 1.6.7: 검색으로 고른 곳을 찜처럼 넣는다
    return await core.recommend(trip_id, body, (lambda snap: fixed_recommend(snap, include)) if include else fixed_recommend)


# --- 세션 모드·목적지 (계약 1.4) ------------------------------------------------
# 세션 모드(서버 ①), mode_switch 질문(서버 ②), 목적지 확정은 core가 맡는다. 목적지 확정은 조건 변경이라 여행 모드에서만
# 저장한다. 목적지 고르기 질문(choose)은 아직 없다.


@app.get("/v1/sessions/{session_id}", response_model=SessionState)
async def get_session(session_id: str):
    return core.get_session(session_id)


@app.get("/v1/sessions/{session_id}/snapshot", response_model=SessionSnapshot)
async def get_session_snapshot(session_id: str):
    """새로고침 복구(1.6.4): 세션·진행 중 여행·조건 원장·확정 일정·열린 변경안·후보·시계·seq를 한 번에 돌려준다.
    읽기만 한다(질문을 다시 걸거나 유효 시간을 늘리지 않는다). 지난 이벤트는 다시 보내지 않는다."""
    return core.session_snapshot(session_id)


# 서버 STT(1.5.2, docs/iaynu/stt-server-design.md). 흐름과 제한은 server/stt/에 있다.
# STT_ENGINE이 비었으면(기본) 예전처럼 본문을 읽지 않고 늘 failed + STT_FAILED + 터치 안내다.
# STT_ENGINE=openai|fake면: 모르는 세션 404, WAV(PCM 16bit, 모노, 16kHz)가 아니거나 512KB를 넘으면 422,
# 그 밖은 200 + status. 오디오와 받아쓴 글은 저장하거나 로그에 남기지 않는다.
STT_NOT_READY_SAY = "음성 인식을 아직 쓸 수 없어요. 화면으로 눌러 주세요."
STT_REQUEST_BODY = {
    "required": True,
    "description": "녹음 그대로(WAV, PCM 16bit, 모노, 16kHz). multipart가 아니다.",
    "content": {"audio/wav": {"schema": {"type": "string", "format": "binary"}}},
}
SPEECH_RESPONSES = {
    200: {"description": "응답 문장의 소리(1.5.2). audio/mpeg 바이트다(여러 문장이면 문장 소리를 이어 붙인 하나). "
                         "아직 만드는 중이면 최대 3.5초 기다렸다가 낸다. 셸은 응답의 Content-Type을 보고 재생한다.",
          "content": {"audio/mpeg": {"schema": {"type": "string", "format": "binary"}}}},
    404: {"description": "NOT_FOUND. 서버 TTS가 꺼져 있을 때(TTS_ENGINE 비움, 기본), 기다리는 3.5초 안에 만들지 못했거나 만들기에 실패한 소리, 모르는 ID, 캐시에서 밀려났거나 서버가 다시 시작해 없어진 소리. 셸은 단말 TTS로 text를 읽는다.", "model": ErrorResponse},
}


async def _read_wav(request: Request) -> bytes:
    """본문을 크기 상한까지만 읽는다. Content-Length가 넘으면 읽기 전에, 읽는 중 누적이 넘으면 그 자리에서 422."""
    too_large = ApiError(ErrorCode.VALIDATION_ERROR, "녹음이 너무 큽니다(512KB 이하)")
    length = request.headers.get("content-length")
    if length is not None and length.strip().isdigit() and int(length) > stt_config.MAX_BYTES:
        raise too_large
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > stt_config.MAX_BYTES:
            raise too_large
    return bytes(data)


@app.post("/v1/sessions/{session_id}/stt", response_model=SttResult, openapi_extra={"requestBody": STT_REQUEST_BODY})
async def session_stt(session_id: str, request: Request) -> SttResult:
    received_at = time.monotonic()
    request.state.session_id = session_id
    engine_name = stt_config.engine()
    if engine_name is None:
        return SttResult(status="failed", stt_id="stt-" + uuid.uuid4().hex, error_code="STT_FAILED",
                         say=STT_NOT_READY_SAY)
    if not core.session_known(session_id):
        raise ApiError(ErrorCode.NOT_FOUND, "모르는 세션입니다")
    wav = await _read_wav(request)
    try:
        audio_ms = stt_wav.duration_ms(wav)
    except stt_wav.WavError:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "WAV(PCM 16bit, 모노, 16kHz)가 아닙니다") from None
    return await stt_service.transcribe(session_id, wav, audio_ms, engine_name, received_at)


@app.get("/v1/speech/{speech_id}", responses=SPEECH_RESPONSES, response_class=Response)
async def get_speech(speech_id: str):
    # 소리를 audio/mpeg로 내준다(응답이 여러 문장이면 문장 소리를 이어 붙여서). 턴은 소리를 기다리지 않으므로 아직
    # 만드는 중이면 여기서 최대 3.5초(tts.config.get_wait_s) 기다린다. TTS가 꺼졌거나(기본) 그 안에 못 만들었거나
    # 캐시에 없으면(실패·만료·재시작·모르는 ID) 404이고 셸은 내장 TTS로 text를 읽는다. 소리는 메모리 캐시에만 있다
    # (server/tts/). 독스트링은 openapi에 실리므로 주석으로 둔다.
    audio = await tts_service.audio_wait(speech_id)
    if audio is None:
        raise ApiError(ErrorCode.NOT_FOUND, "그 응답 소리가 없습니다")
    return Response(content=audio, media_type=tts_config.MEDIA_TYPE)


@app.put("/v1/sessions/{session_id}/mode", response_model=ModeChangeResult)
async def change_mode(session_id: str, body: ModeChange):
    # 안내 고정 문장의 소리: 미리 만든 파일로 올라와 있지 않으면 뒤에서 만들기 시작만 한다(기다리지 않는다).
    # 이번 안내는 core가 만들기를 시작하고 speech_id를 붙인다(GET이 기다린다). 꺼졌으면 아무것도 안 함.
    tts_service.warm_soon(core_module.ANNOUNCE_TEXT.values())
    return core.change_mode(session_id, body)


@app.post("/v1/trips/{trip_id}/destination", response_model=DestinationResult)
async def set_destination(trip_id: str, body: DestinationSet):
    return core.set_destination(trip_id, body, fixed_destination)


# --- 계약 1.5: 준비 질문·초안 고치기·출발 ---------------------------------------------
# 준비 질문은 진행 중 여행의 세션 질문으로 건다(동행·무드 답의 변환은 서버 ③ 남은 일). 초안 고치기는 서버 ⑦,
# 출발은 서버 ⑧.

# 준비 질문 표(PREP_QUESTIONS)·순서(ORDER)·질문 모양은 app/prep.py에 있다(음성 시작·음성 답이 같은 것을 쓴다).


@app.post("/v1/trips/{trip_id}/ask", response_model=AskResult)
async def ask_prep_question(trip_id: str, body: AskRequest):
    # key가 없으면 처음부터 다시: 준비 질문 순서(prep.ORDER)의 첫 질문부터, 아는 답도 다시 묻는다(질문의 again 표시).
    # 질문을 세션에 건다(음성 시작이 거는 질문과 같다): 보기 버튼(choice)과 말 답이 이 질문에 묶이고, 답하면
    # 음성과 같은 순서로 다음 질문을 잇는다(app/prep.py).
    key = body.key or prep.ORDER[0]
    text = prep.text(key)
    reply = TurnReply(template_id="ask.prep." + key, text=text,
                      pending_question=prep.question(trip_id, key, again=body.key is None),
                      speech_id=await tts_service.speech_for(text))  # 서버 TTS: 만들기만 시작하고 기다리지 않는다(꺼졌으면 None)
    return core.ask_prep(trip_id, body, reply)


@app.post("/v1/proposals/{proposal_id}/revise", response_model=ProposalResult)
async def revise_proposal(proposal_id: str, body: ProposalRevise):
    # 코스 초안 고치기(서버 ⑦). 음성 edit_plan(app/revise.py)과 같은 core 연산이다.
    return await core.revise(proposal_id, body, fixed_revise, fixed_via)


@app.post("/v1/trips/{trip_id}/depart", response_model=Trip)
async def depart(trip_id: str, body: DepartRequest):
    return core.depart(trip_id, body)


# --- 계산 콜백 --------------------------------------------------------------
# STUB_MODE에 따라 stub이나 실제 M4·M5를 부른다(부를 때마다 읽는다). 이름의 fixed_는 stub만 있던 때의 것이고,
# 테스트가 이 이름을 가져다 쓰므로 그대로 둔다. M4의 saved·prefs 인자는 찜·기억 저장소가 생기면 넘긴다.


def fixed_recommend(snapshot: ConditionLedger, include: Sequence[str] = ()) -> List[Candidate]:
    if include:
        return stubs.load("m4").recommend(snapshot, [], [], include_place_ids=include)
    return stubs.load("m4").recommend(snapshot, [], [])


def fixed_plan(stops: List[str], snapshot: ConditionLedger) -> Itinerary:
    return stubs.load("m5").plan(stops, snapshot)


def fixed_replan(event: Dict[str, Any], itinerary: Itinerary, snapshot: ConditionLedger) -> Dict[str, Any]:
    return stubs.load("m5").replan(event, itinerary, snapshot)


def fixed_clock(event: Dict[str, Any], itinerary: Itinerary, snapshot: ConditionLedger) -> Dict[str, Any]:
    return stubs.load("m5").move_clock(event, itinerary, snapshot)  # 1.6 시연 시계(planner/demo_clock.py)


def has_clock() -> bool:
    return hasattr(stubs.load("m5"), "move_clock")


def fixed_revise(op: str, itinerary: Itinerary, snapshot: ConditionLedger, place_id: Optional[str],
                 **more: Any) -> Dict[str, Any]:
    return stubs.load("m5").revise_draft(op, itinerary, snapshot, place_id, **more)  # more: 1.6 move의 to_rank


def fixed_via(itinerary: Itinerary, snapshot: ConditionLedger) -> List[dict]:
    return stubs.load("m5").via_options(itinerary, snapshot)


def fixed_destination(trip_id: str, query: Optional[str], place_id: Optional[str]) -> List[dict]:
    return stubs.load("m5").resolve_destination(trip_id, query, place_id)


def fixed_summary(trip: Trip) -> TripSummary:
    # 방문 요약·조건 만료·visit_record는 아직 없다(3주차 기억·종료 작업).
    return load("trip_summary", TripSummary)


# --- 일정·승인 --------------------------------------------------------------


class AdjustedCourse(ItineraryCreate):
    trim: bool
    expected_return: str


@app.post("/v1/demo/adjusted-course", response_model=ProposalResult, include_in_schema=False)
async def adjusted_course(body: AdjustedCourse):
    from app.errors import ApiError
    from planner import Call, to_itinerary
    from planner.adjustments import calculate, eligible
    from schemas import ErrorCode
    from travel.context import contexts

    def checked_plan(ids, snapshot):
        call = Call(snapshot)
        plan = calculate(call, ids, trim=body.trim, fixed=True)
        if not eligible(plan) or not plan.return_eta or plan.return_eta.isoformat() != body.expected_return:
            raise ApiError(ErrorCode.INVALID_STATE, "이동 시간이 바뀌었어요. 코스를 다시 비교해 주세요.")
        contexts.update(snapshot.trip_id, course_drafted=True)
        return to_itinerary(plan, snapshot, call.places)

    return await core.create_itinerary(body, checked_plan, fixed_via)


@app.post("/v1/itineraries", response_model=ProposalResult)
async def create_itinerary(body: ItineraryCreate):
    return await core.create_itinerary(body, fixed_plan, fixed_via)


@app.post("/v1/itineraries/{itinerary_id}/approve", response_model=DecisionResult)
async def approve_itinerary(request: Request, itinerary_id: str, body: ItineraryApprove):
    request.state.input_mode = body.input_mode
    fp = fingerprint("itinerary.approve", body, itinerary_id=itinerary_id)
    return core.decide(
        body.proposal_id, body.request_id, body.base_version, "approve", body.input_mode, fp,
        itinerary_id=itinerary_id,
    )


@app.post("/v1/proposals/{proposal_id}/decision", response_model=DecisionResult)
async def decide_proposal(request: Request, proposal_id: str, body: ProposalDecision):
    request.state.input_mode = body.input_mode
    fp = fingerprint("proposal.decision", body, proposal_id=proposal_id)
    return core.decide(proposal_id, body.request_id, body.base_version, body.decision, body.input_mode, fp)


@app.post("/v1/trips/{trip_id}/revert", response_model=ProposalResult)
async def revert(trip_id: str, body: RevertRequest):
    # 지금 확정본(event["current"])은 core.revert가 잠금 안에서 읽어 넣는다(계약 1.5.1, 개발 C EC-R5).
    return await core.revert(trip_id, body, fixed_replan)


@app.post("/v1/trips/{trip_id}/end", response_model=TripSummary)
async def end_trip(trip_id: str, body: TripEnd):
    summary = core.end_trip(trip_id, body, fixed_summary)
    stubs.load("m5").discard_trip(trip_id)  # 여행별 계산 문맥을 버린다(stub은 아무것도 하지 않는다)
    return summary


# --- 대화 턴 ----------------------------------------------------------------
# 접수한 턴은 대화 파이프라인(app/pipeline.py)이 백그라운드에서 처리하고 결과를 WS turn.state로 보낸다.
# 새로 만든 턴에만 1번 시작한다(재전송된 생성 요청은 다시 시작하지 않는다).

_turn_tasks: Set["asyncio.Task"] = set()  # 참조를 잡아 두지 않으면 실행 전에 사라질 수 있다


def start_pipeline(turn_id: str) -> None:
    task = asyncio.create_task(pipeline.run(turn_id))
    _turn_tasks.add(task)
    task.add_done_callback(_turn_tasks.discard)


@app.post("/v1/turns", status_code=202, response_model=Turn)
async def create_turn(body: TurnCreate):
    turn, created = core.create_turn(body)
    if created:
        start_pipeline(turn.id)
    return turn


@app.post(
    "/v1/turns/{turn_id}/cancel",
    response_model=Turn,
    responses={202: {"description": "아직 생성 요청이 오지 않은 턴. 취소를 기록했고, 뒤늦은 생성 요청은 TURN_CANCELLED로 거절한다. 본문 없음."}},
)
async def cancel_turn(turn_id: str, body: TurnCancel):
    turn = core.cancel_turn(turn_id, body)
    if turn is None:
        return Response(status_code=202)
    return turn


@app.post("/v1/eval/text-turn", response_model=TurnResult)
async def eval_text_turn(request: Request, body: EvalTextTurn):
    request.state.input_mode = "text"
    turn = load(
        "turn",
        Turn,
        session_id=body.session_id,
        request_id=body.request_id,
        text=body.text,
        input_mode="text",
        state="speaking",
        created_at=clock.now(),
    )
    return TurnResult(turn=turn, intent=load("intent", Intent), reply=load("reply", TurnReply))


# --- 상황 주입 --------------------------------------------------------------


@app.put("/v1/demo/origin", include_in_schema=False)
def set_demo_origin(body: Any = Body(...)):
    """시연: 여행의 출발·귀가 지점을 좌표로 바꾼다(자유 주소 검색). 코스를 만들기 전에만 받는다(여행 도중 집이 바뀌지 않게).
    본문 {trip_id, lat, lng}. 한국 범위 밖 좌표·모르는 여행·이미 코스를 만든 여행은 거절한다."""
    from fastapi import HTTPException
    from travel.context import contexts
    from travel.engine.schemas import GeoPoint

    if not isinstance(body, dict):
        raise HTTPException(422, "본문 형식이 올바르지 않습니다.")
    trip_id, lat, lng = body.get("trip_id"), body.get("lat"), body.get("lng")
    if not isinstance(trip_id, str) or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lat, lng)) \
            or not (33 < lat < 39 and 125 < lng < 131):
        raise HTTPException(422, "여행과 한국 안의 좌표가 필요합니다.")
    ctx = contexts.get(trip_id)
    if ctx.course_drafted:
        raise HTTPException(409, "코스를 만든 뒤에는 출발지를 바꿀 수 없습니다.")
    point = GeoPoint(lat=lat, lng=lng)
    fx = ctx.providers
    # 지역 파일이 모르는 지점이라 구간표에 이름(키)을 붙인다. 이 지점이 낀 구간만 직선거리 추정식으로 채우고
    # (실도로 시간이 기록되면 그 값이 먼저다), 기존 구간·다른 규칙은 바꾸지 않는다.
    key = "custom-origin"
    fx.points[key] = point
    keep = fx._legs._only
    fx._legs._locate = fx._loc
    fx._legs._only = lambda a, b: key in (a, b) or (keep is not None and keep(a, b))
    fx._legs._estimated = {k: v for k, v in fx._legs._estimated.items() if key not in k.split(">")}
    contexts.update(trip_id, home=point, position=point)
    return {"trip_id": trip_id, "lat": lat, "lng": lng}


@app.post("/v1/demo/inject", response_model=DemoInjectResult)
async def demo_inject(body: DemoInject):
    return await core.inject_situation(body, fixed_replan, fixed_clock if has_clock() else None, fixed_via)


@app.get("/v1/demo/clock", response_model=DemoClock)
async def demo_clock(session_id: str):
    """세션의 진행 중 여행이 판단에 쓰는 시각(1.6, 읽기만). 진행 중 여행이 없으면 지금 시작하면 될 시계를 본다."""
    return core.demo_clock(session_id)


# --- 기억 -------------------------------------------------------------------


@app.post("/v1/memory", response_model=MemoryItem)
async def create_memory(body: MemoryCreate):
    return load("memory", MemoryItem, kind=body.kind, content=body.content)


@app.get("/v1/memory", response_model=MemoryList)
async def list_memory():
    return MemoryList(items=[load("memory", MemoryItem)])


@app.patch("/v1/memory/{memory_id}", response_model=MemoryItem)
async def update_memory(memory_id: str, body: MemoryUpdate):
    overrides = {"id": memory_id}
    if body.content is not None:
        overrides["content"] = body.content
    return load("memory", MemoryItem, **overrides)


@app.delete("/v1/memory/{memory_id}", response_model=MemoryItem)
async def delete_memory(memory_id: str):
    return load("memory", MemoryItem, id=memory_id, deleted_at=clock.now())


# --- 지표 -------------------------------------------------------------------


@app.get("/v1/metrics/events", response_model=MetricEventList)
async def metric_events():
    return MetricEventList(events=store.all())


@app.get("/v1/metrics/summary", response_model=MetricsSummary)
async def metric_summary():
    # 집계는 C(M4)의 순수 함수가 맡는다. 연결 전까지 고정 데이터에 서버 엔진 상태(engine)만 더한다.
    summary = load("metrics_summary", MetricsSummary)
    # metrics.llm: 버린 M2 호출 수(llm_stats)와 LLM 상태(켜짐·멈춤·쉬는 중·오늘 추정 지출. 키는 싣지 않는다)
    llm = {**llm_stats(), **nlu_llm_status()}
    # metrics.tts: 서버 TTS 켜짐·엔진·셈(made·hit·timeout·failed·limit…)·오늘 호출 수·고정 소리 수(문장 글·키 없음)
    return summary.model_copy(update={"metrics": {**summary.metrics, "engine": engine_stats(), "llm": llm,
                                                  "tts": tts_service.summary()}})


@app.post("/v1/metrics/device-logs", response_model=DeviceLogAck)
async def device_logs(body: DeviceLogBatch):
    return DeviceLogAck(batch_id=body.batch_id, accepted=len(body.events))
