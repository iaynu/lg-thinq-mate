"""M6 코어 백엔드 뼈대. 개정안 4-4의 REST API를 schemas.py 모델로 선언하고 고정 데이터를 돌려준다.

여행·조건 원장·후보 목록 버전·일정·변경안·턴은 app/core.py가 메모리 저장소(app/store.py)에 보관하고
버전 검사·멱등·승인 게이트·턴 취소를 한다. 추천 후보와 코스 내용(M4·M5 몫)은 아직 고정 데이터다.
영상·장소·기억·지표·평가 API는 아직 고정 데이터만 돌려준다.
실행: server/ 에서 `uvicorn app.main:app --reload`
"""

from typing import Optional

from fastapi import FastAPI, File, Form, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from app import clock, ws
from app.core import Core, fingerprint
from app.errors import ApiError, error_response
from app.events import bus
from app.fixtures import load
from app.metrics import store
from app.store import MemoryStore
from app.middleware import ContractMiddleware
from schemas import (
    CONTRACT_VERSION,
    ChangeProposal,
    ConditionLedger,
    ConditionPatch,
    DecisionResult,
    DemoInject,
    DemoInjectResult,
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
    PlaceConfirm,
    PlaceList,
    ProposalDecision,
    ProposalResult,
    RecommendRequest,
    RecommendResponse,
    RevertRequest,
    SavedContent,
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

app = FastAPI(
    title="Travel Mate Core API",
    version=CONTRACT_VERSION,
    responses={code: {"model": ErrorResponse} for code in (404, 409, 422, 429, 500, 503)},
)
app.add_middleware(ContractMiddleware)
app.include_router(ws.router)

state = MemoryStore()
core = Core(state, bus, store)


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


@app.post("/v1/contents", response_model=SavedContent)
async def create_content(
    request: Request,
    file: UploadFile = File(...),
    request_id: str = Form(...),
    title: Optional[str] = Form(None),
    source_url: Optional[str] = Form(None),
):
    request.state.request_id = request_id
    # 파일은 저장하지 않는다(M3·저장소 연결 전).
    return load(
        "content",
        SavedContent,
        file_ref=file.filename or "upload",
        title=title,
        source_url=source_url,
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
    # 후보 내용은 M4 연결 전까지 고정 데이터. 5개 미만이어도 오류가 아니라 shortage=true(R-16).
    return core.recommend(trip_id, body, lambda record: load("recommend", RecommendResponse))


# --- 일정·승인 --------------------------------------------------------------


@app.post("/v1/itineraries", response_model=ProposalResult)
async def create_itinerary(body: ItineraryCreate):
    # 코스 내용은 M5 연결 전까지 고정 데이터. 버전·ID는 core가 채운다.
    return core.create_itinerary(body, lambda record: load("itinerary", Itinerary))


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
    return core.revert(trip_id, body)


@app.post("/v1/trips/{trip_id}/end", response_model=TripSummary)
async def end_trip(trip_id: str, body: TripEnd):
    # 종료 요청의 버전 검사·방문 요약은 아직 정하지 않았다. 여행 상태만 바꾸고 요약은 고정 데이터.
    summary = load("trip_summary", TripSummary)
    summary.trip = core.end_trip(trip_id)
    return summary


# --- 대화 턴 ----------------------------------------------------------------


@app.post("/v1/turns", status_code=202, response_model=Turn)
async def create_turn(body: TurnCreate):
    # 결과는 WS turn.state로 보낸다. 대화 이해·응답 파이프라인(M2)은 아직 연결하지 않았다.
    return core.create_turn(body)


@app.post("/v1/turns/{turn_id}/cancel", response_model=Turn)
async def cancel_turn(turn_id: str, body: TurnCancel):
    turn = core.cancel_turn(turn_id, body)
    if turn is None:
        # 생성 요청보다 취소가 먼저 왔다. 기록은 했고, 뒤늦은 생성 요청은 TURN_CANCELLED로 거절한다.
        raise ApiError(ErrorCode.NOT_FOUND, "아직 없는 턴입니다. 취소를 기록했습니다")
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
    return DemoInjectResult(request_id=body.request_id, kind=body.kind)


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
    # 집계는 C(M4)의 순수 함수가 맡는다. 연결 전까지 고정 데이터.
    return load("metrics_summary", MetricsSummary)


@app.post("/v1/metrics/device-logs", response_model=DeviceLogAck)
async def device_logs(body: DeviceLogBatch):
    return DeviceLogAck(batch_id=body.batch_id, accepted=len(body.events))
