"""M6 코어 백엔드 뼈대. 개정안 4-4의 REST API를 schemas.py 모델로 선언하고 고정 데이터를 돌려준다.

여행·조건 원장·후보 목록 버전·일정·변경안·턴은 app/core.py가 메모리 저장소(app/store.py)에 보관하고
버전 검사·멱등·승인 게이트·턴 취소를 한다. 추천 후보와 코스 내용은 stubs.load로 가져온 M4·M5가 계산한다
(기본은 stub의 고정 데이터, STUB_MODE=m3,m7이면 개발 C의 실제 엔진).
영상·장소·기억·지표·평가 API는 아직 고정 데이터만 돌려준다.
실행: server/ 에서 `uvicorn app.main:app --reload`. 워커는 1개만 쓴다(--workers를 주지 않는다): 상태가 프로세스 메모리에 있다.
"""

import asyncio
import os
from contextlib import asynccontextmanager
from typing import Annotated, Any, Dict, List, Optional, Set

from fastapi import FastAPI, Form, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException

import stubs
from app import clock, ws
from app.core import Core, engine_stats, fingerprint, shutdown_engine_pool
from app.pipeline import Pipeline
from app.errors import ApiError, error_response
from app.events import bus
from app.fixtures import load
from app.metrics import store
from app.store import MemoryStore
from app.middleware import ContractMiddleware
from schemas import (
    CONTRACT_VERSION,
    Candidate,
    ConditionLedger,
    ConditionPatch,
    ContentCreate,
    DecisionResult,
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
    PendingQuestion,
    PlaceConfirm,
    PlaceList,
    ProposalDecision,
    ProposalResult,
    RecommendRequest,
    RecommendResponse,
    RevertRequest,
    SavedContent,
    SessionState,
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
from travel.providers import check_fixture

def cors_origins() -> List[str]:
    """CORS_ALLOW_ORIGINS(쉼표로 구분한 출처)에 적은 출처를 localhost 외에 더 허용한다. 비우면 localhost만."""
    return [o.strip().rstrip("/") for o in os.environ.get("CORS_ALLOW_ORIGINS", "").split(",") if o.strip()]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    check_fixture()  # 지역 파일(TRAVEL_FIXTURE)이 잘못됐으면 여기서 시작에 실패한다
    yield
    # 서버 종료 때 엔진 전용 스레드 풀을 정리한다(줄 선 계산은 취소, 도는 스레드는 기다리지 않는다).
    shutdown_engine_pool()


app = FastAPI(
    title="Travel Mate Core API",
    lifespan=lifespan,
    version=CONTRACT_VERSION,
    responses={code: {"model": ErrorResponse} for code in (404, 409, 422, 429, 500, 503)},
)
app.add_middleware(ContractMiddleware)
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


@app.get("/v1/trips/{trip_id}/conditions", response_model=ConditionLedger)
async def get_conditions(trip_id: str):
    return core.get_ledger(trip_id)


@app.patch("/v1/trips/{trip_id}/conditions", response_model=ConditionLedger)
async def patch_conditions(trip_id: str, body: ConditionPatch):
    return core.patch_conditions(trip_id, body)


@app.post("/v1/trips/{trip_id}/recommend", response_model=RecommendResponse)
async def recommend(trip_id: str, body: RecommendRequest):
    # 5개 미만이어도 오류가 아니라 shortage=true(R-16).
    return await core.recommend(trip_id, body, fixed_recommend)


# --- 세션 모드·목적지 (계약 1.4) ------------------------------------------------
# 세션 모드는 고정 응답만 돌려준다: 계약 모양을 먼저 선언했고 실제 동작(세션 상태, 모드 검사, mode_switch 질문,
# mode.changed 이벤트)은 후속 PR(서버 ①)에서 core에 연결한다. 그전까지 상태를 바꾸지 않고, 세션 ID도 확인하지 않는다.
# 목적지 확정은 core가 맡는다(고르기 질문 choose는 아직 없다).


@app.get("/v1/sessions/{session_id}", response_model=SessionState)
async def get_session(session_id: str):
    return load("session", SessionState, session_id=session_id)


@app.put("/v1/sessions/{session_id}/mode", response_model=ModeChangeResult)
async def change_mode(session_id: str, body: ModeChange):
    # 고정 응답: 진행 중 여행(trip-stub-1)이 있다고 보고, travel에서 나가면 mode_switch 질문을 함께 돌려준다.
    question = None if body.mode == "travel" else load("mode_switch_question", PendingQuestion)
    return ModeChangeResult(
        session=load("session", SessionState, session_id=session_id, mode=body.mode),
        trip=load("trip", Trip, session_id=session_id),
        question=question,
    )


@app.post("/v1/trips/{trip_id}/destination", response_model=DestinationResult)
async def set_destination(trip_id: str, body: DestinationSet):
    return core.set_destination(trip_id, body, fixed_destination)


# --- 계산 콜백 --------------------------------------------------------------
# STUB_MODE에 따라 stub이나 실제 M4·M5를 부른다(부를 때마다 읽는다). 이름의 fixed_는 stub만 있던 때의 것이고,
# 테스트가 이 이름을 가져다 쓰므로 그대로 둔다. M4의 saved·prefs 인자는 찜·기억 저장소가 생기면 넘긴다.


def fixed_recommend(snapshot: ConditionLedger) -> List[Candidate]:
    return stubs.load("m4").recommend(snapshot, [], [])


def fixed_plan(stops: List[str], snapshot: ConditionLedger) -> Itinerary:
    return stubs.load("m5").plan(stops, snapshot)


def fixed_replan(event: Dict[str, Any], itinerary: Itinerary, snapshot: ConditionLedger) -> Dict[str, Any]:
    return stubs.load("m5").replan(event, itinerary, snapshot)


def fixed_destination(trip_id: str, query: Optional[str], place_id: Optional[str]) -> List[dict]:
    return stubs.load("m5").resolve_destination(trip_id, query, place_id)


def fixed_summary(trip: Trip) -> TripSummary:
    # 방문 요약·조건 만료·visit_record는 아직 없다(3주차 기억·종료 작업).
    return load("trip_summary", TripSummary)


# --- 일정·승인 --------------------------------------------------------------


@app.post("/v1/itineraries", response_model=ProposalResult)
async def create_itinerary(body: ItineraryCreate):
    return await core.create_itinerary(body, fixed_plan)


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
    # M5가 무엇이 바뀌는지 계산하려면 지금 확정본이 필요한데 core의 event에 없어 여기서 덧붙인다.
    # base_version이 지금 버전과 다르면 core가 계산 전후에 STALE_VERSION으로 막으므로 다른 버전이 섞이지 않는다.
    with state.transaction():
        record = state.get_trip(trip_id)
        current = record.itineraries.get(body.base_version) if record else None

    def replan(event: Dict[str, Any], itinerary: Itinerary, snapshot: ConditionLedger) -> Dict[str, Any]:
        return fixed_replan({**event, "current": current}, itinerary, snapshot)

    return await core.revert(trip_id, body, replan)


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


@app.post("/v1/demo/inject", response_model=DemoInjectResult)
async def demo_inject(body: DemoInject):
    return await core.inject_situation(body, fixed_replan)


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
    return summary.model_copy(update={"metrics": {**summary.metrics, "engine": engine_stats()}})


@app.post("/v1/metrics/device-logs", response_model=DeviceLogAck)
async def device_logs(body: DeviceLogBatch):
    return DeviceLogAck(batch_id=body.batch_id, accepted=len(body.events))
