from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID

import httpx
from fastapi import FastAPI, Header, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .agent_bridge import AgentBridge
from .agent_tools import Coordinates, MockTravel
from .config import PROJECT_ROOT, Settings
from .content_api import build_content_router
from .gilmok_api import build_gilmok_router
from .realtime import INSTRUCTIONS, MAX_OFFER_BYTES as MAX_OFFER_BYTES, RealtimeError, create_call, read_sdp_offer
from .events import EventRegistry, TravelEvent, utcnow
from .travel.places_api import build_places_router
from .wake import LOOPBACK, listen_for_wake, wake_available


class Status(BaseModel):
    api_key_configured: bool
    model: str
    wake_word: str
    wake_available: bool
    agent_mode: Literal["mock", "live"]


def create_app(
    settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    config = settings if settings is not None else Settings()
    agent_mode = "live" if config.jarvis_travel_api_url else "mock"
    events = EventRegistry()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15), transport=transport) as client:
            application.state.http = client
            application.state.agents = AgentBridge(config, INSTRUCTIONS, client)
            try:
                yield
            finally:
                await application.state.agents.shutdown()

    application = FastAPI(title="JARVIS Voice API", version="0.1.0", lifespan=lifespan)
    gilmok = build_gilmok_router(config)
    application.include_router(gilmok)
    application.state.gilmok_scenes = gilmok.scenes
    application.include_router(build_content_router(config))
    application.include_router(build_places_router(config))

    @application.get("/api/health", response_model=Status)
    async def health(response: Response) -> Status:
        response.headers["Cache-Control"] = "no-store"
        return Status(
            api_key_configured=config.api_key_configured,
            model=config.openai_realtime_model,
            wake_word=config.wake_word,
            wake_available=wake_available(config),
            agent_mode=agent_mode,
        )

    @application.websocket("/api/wake/listen")
    async def wake_listener(websocket: WebSocket):
        await listen_for_wake(websocket, config)

    @application.post(
        "/api/realtime/session",
        status_code=201,
        response_class=Response,
        openapi_extra={
            "requestBody": {"required": True, "content": {"application/sdp": {"schema": {"type": "string"}}}},
            "responses": {"201": {"content": {"application/sdp": {"schema": {"type": "string"}}}}},
        },
    )
    async def start_session(request: Request, x_jarvis_event_channel: UUID | None = Header(default=None)) -> Response:
        media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if media_type != "application/sdp":
            raise HTTPException(415, "application/sdp 형식이 필요합니다.")
        if not config.api_key_configured:
            raise HTTPException(503, "프로젝트 루트의 .env에 OPENAI_API_KEY를 설정하고 서버를 다시 실행해 주세요.")

        offer = await read_sdp_offer(request)

        try:
            call = await create_call(request.app.state.http, config, offer)
        except RealtimeError as error:
            raise HTTPException(error.status, error.detail) from error
        headers = {"Cache-Control": "no-store"}
        if call.call_id:
            inbox = events.subscribe(str(x_jarvis_event_channel)) if x_jarvis_event_channel and is_loopback(request) else None
            token = await request.app.state.agents.attach(call.call_id, inbox)
            if token:
                headers["X-Jarvis-Agent-Session"] = token
                headers["X-Jarvis-Agent-Mode"] = agent_mode
        return Response(
            call.answer,
            status_code=201,
            media_type="application/sdp",
            headers=headers,
        )

    @application.get("/api/realtime/session/{token}", status_code=204)
    async def tool_session_status(token: str, request: Request) -> Response:
        return Response(
            status_code=204 if token in request.app.state.agents.tasks else 404,
            headers={"Cache-Control": "no-store"},
        )

    @application.delete("/api/realtime/session/{token}", status_code=204)
    async def close_session(token: str, request: Request) -> Response:
        await request.app.state.agents.close(token)
        return Response(status_code=204)

    @application.get("/api/events/{channel}/stream")
    async def event_stream(channel: UUID, request: Request):
        require_loopback(request)
        inbox = events.subscribe(str(channel))
        if inbox is None:
            raise HTTPException(503, "열린 알림 채널이 너무 많습니다.")
        return StreamingResponse(
            inbox.stream(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def event_inbox(channel: UUID, request: Request):
        require_loopback(request)
        inbox = events.channels.get(str(channel))
        if inbox is None:
            raise HTTPException(404, "음성 콘솔에서 능동 알림을 먼저 켜 주세요.")
        return inbox

    @application.post("/api/events/{channel}", status_code=202)
    async def receive_event(channel: UUID, event: TravelEvent, request: Request):
        inbox = event_inbox(channel, request)
        if event.mode != agent_mode:
            raise HTTPException(409, "이벤트의 실행 모드가 콘솔과 다릅니다.")
        return {"status": inbox.submit(event)}

    @application.post("/api/events/{channel}/location", status_code=202)
    async def receive_location(channel: UUID, location: Coordinates, request: Request):
        inbox = event_inbox(channel, request)
        voice = request.app.state.agents.voice_for(inbox)
        if not voice and agent_mode == "live":
            inbox.last_location = location
            return {"submitted": []}
        travel = voice.travel if voice else MockTravel()
        travel.location = location
        travel.started_at = utcnow().isoformat(timespec="seconds")
        return {"submitted": inbox.observe_location(location, travel, mode=agent_mode)}

    @application.post("/api/realtime/session/{token}/notify", status_code=202)
    async def notify(token: str, event_id: str, request: Request):
        require_loopback(request)
        status = await request.app.state.agents.notify(token, event_id)
        return Response(status_code=status)

    frontend = PROJECT_ROOT / "frontend" / "dist"
    if frontend.is_dir():
        @application.get("/gilmok/", include_in_schema=False)
        async def gilmok_page():
            return FileResponse(frontend / "index.html")

        application.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
    return application


app = create_app()


def is_loopback(request: Request) -> bool:
    return request.client is not None and request.client.host in LOOPBACK


def require_loopback(request: Request):
    if not is_loopback(request):
        raise HTTPException(403, "로컬 음성 콘솔을 통해 이벤트를 받을 수 있습니다.")
