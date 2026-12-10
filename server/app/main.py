"""M6 코어 백엔드 뼈대. 개정안 4-4의 REST API를 schemas.py 모델로 선언하고 고정 데이터를 돌려준다.

저장·승인 게이트·멱등·턴 취소는 아직 없다. 같은 요청을 반복해도 매번 같은 고정 데이터가 나간다.
실행: server/ 에서 `uvicorn app.main:app --reload`
"""

from typing import Annotated

from fastapi import FastAPI, Form, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from app import clock, ws
from app.errors import ApiError, error_response
from app.fixtures import load
from app.metrics import store
from app.middleware import ContractMiddleware
from schemas import (
    CONTRACT_VERSION,
    ChangeProposal,
    ConditionLedger,
    ConditionPatch,
    ContentCreate,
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


# --- 고정 데이터 조립 -------------------------------------------------------


def _proposal(**overrides) -> ChangeProposal:
    proposal = load("proposal", ChangeProposal, **overrides)
    proposal.proposed = load(
        "itinerary",
        Itinerary,
        id=proposal.itinerary_id,
        version=proposal.base_version + 1,
        status="draft",
    )
    return proposal


def _decision(proposal_id: str, base_version: int, decision: str, **overrides) -> DecisionResult:
    status = {"approve": "approved", "reject": "rejected", "hold": "open"}[decision]
    proposal = _proposal(id=proposal_id, base_version=base_version, status=status, **overrides)
    itinerary = None
    if decision == "approve":
        itinerary = proposal.proposed.model_copy(update={"status": "confirmed"})
    return DecisionResult(proposal=proposal, itinerary=itinerary)


# --- 영상·장소 --------------------------------------------------------------


class ContentUpload(ContentCreate):
    """multipart 폼 전체. 파일과 ContentCreate를 따로 받으면 422가 나서 상속으로 합친다."""

    file: UploadFile


@app.post("/v1/contents", response_model=SavedContent)
async def create_content(request: Request, body: Annotated[ContentUpload, Form()]):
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
    return load("trip", Trip, session_id=body.session_id, started_at=clock.now())


@app.get("/v1/trips/{trip_id}/conditions", response_model=ConditionLedger)
async def get_conditions(trip_id: str):
    return load("ledger", ConditionLedger, trip_id=trip_id)


@app.patch("/v1/trips/{trip_id}/conditions", response_model=ConditionLedger)
async def patch_conditions(trip_id: str, body: ConditionPatch):
    return load("ledger", ConditionLedger, trip_id=trip_id, version=body.base_version + 1)


@app.post("/v1/trips/{trip_id}/recommend", response_model=RecommendResponse)
async def recommend(trip_id: str, body: RecommendRequest):
    # 후보가 5개 미만이어도 오류가 아니라 shortage=true로 알린다(R-16).
    return load("recommend", RecommendResponse, condition_version=body.base_version)


# --- 일정·승인 --------------------------------------------------------------


@app.post("/v1/itineraries", response_model=ProposalResult)
async def create_itinerary(body: ItineraryCreate):
    proposal = _proposal(
        trip_id=body.trip_id,
        created_by_request_id=body.request_id,
        base_version=0,
        trigger="user",
        status="open",
    )
    return ProposalResult(proposal=proposal)


@app.post("/v1/itineraries/{itinerary_id}/approve", response_model=DecisionResult)
async def approve_itinerary(itinerary_id: str, body: ItineraryApprove):
    return _decision(body.proposal_id, body.base_version, "approve", itinerary_id=itinerary_id)


@app.post("/v1/proposals/{proposal_id}/decision", response_model=DecisionResult)
async def decide_proposal(proposal_id: str, body: ProposalDecision):
    return _decision(proposal_id, body.base_version, body.decision)


@app.post("/v1/trips/{trip_id}/revert", response_model=ProposalResult)
async def revert(trip_id: str, body: RevertRequest):
    proposal = _proposal(
        trip_id=trip_id,
        created_by_request_id=body.request_id,
        base_version=body.base_version,
        trigger="revert",
        status="open",
    )
    return ProposalResult(proposal=proposal)


@app.post("/v1/trips/{trip_id}/end", response_model=TripSummary)
async def end_trip(trip_id: str, body: TripEnd):
    summary = load("trip_summary", TripSummary)
    summary.trip = load("trip", Trip, id=trip_id, status="ended", ended_at=clock.now())
    return summary


# --- 대화 턴 ----------------------------------------------------------------


@app.post("/v1/turns", status_code=202, response_model=Turn)
async def create_turn(body: TurnCreate):
    return Turn(
        id=body.id,
        session_id=body.session_id,
        request_id=body.request_id,
        supersedes=body.supersedes,
        state="processing",
        input_mode=body.input_mode,
        text=body.text,
        created_at=clock.now(),
    )


@app.post("/v1/turns/{turn_id}/cancel", response_model=Turn)
async def cancel_turn(turn_id: str, body: TurnCancel):
    return load("turn", Turn, id=turn_id, state="cancelled")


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
