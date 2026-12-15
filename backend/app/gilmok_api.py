import asyncio
import json
import secrets
from datetime import datetime
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from .config import Settings
from .content_repository import ContentError, ContentRepository
from .detours import DetourService
from .gilmok import Actor, DemoRoom
from .gilmok_assistant import GILMOK_INSTRUCTIONS, GilmokAssistant
from .gilmok_engine import classify_approval, video_id
from .realtime import RealtimeError, create_call, read_sdp_offer
from .providers import Providers
from .video_analysis import Mode, VideoAnalyzer
from .video_places import VideoLookupError, youtube_url
from .frame_scene import Frame, decode_frames
from .scene_edits import EditError, Operation, SceneEdits
from .scene_service import SceneService
from .video_scene import SceneError
from .wishlist import Wishlist
from .wake import LOOPBACK, SAMPLE_RATE, is_local_websocket, open_recognizer, wake_available

ShortID = Annotated[str, StringConstraints(min_length=1, max_length=64)]
PositiveVersion = Annotated[int, Field(ge=1)]
Minutes = Annotated[int, Field(ge=0, le=180)]
Auth = Annotated[str, Header(max_length=128)]
DECISIONS = Literal["accept", "decline"]
MAX_VOICE_BYTES = SAMPLE_RATE * 2 * 6


class Join(BaseModel):
    invite: Annotated[str, StringConstraints(max_length=80)]


class Cursor(BaseModel):
    token: ShortID
    round_id: ShortID | None = None
    seq: Annotated[int, Field(ge=0)] = 0


class Action(BaseModel):
    round_id: ShortID


class VideoLink(Action):
    url: Annotated[str, StringConstraints(min_length=1, max_length=500)]


class VideoQuestion(Action):
    url: Annotated[str, StringConstraints(max_length=500)] = ""
    # 콘텐츠 DB 목록에서 고른 영상. YouTube 주소가 없는 파일 영상도 이 값으로 조회합니다.
    content_id: ShortID | None = None
    # 비우면 서버 설정(VIDEO_ANALYSIS_MODE)을 따릅니다.
    analysis_mode: Mode | None = None
    # 플레이어가 읽은 영상 길이. 실시간 분석의 비용 상한(읽을 범위)을 정하는 데 씁니다.
    duration_sec: Annotated[float, Field(gt=0, le=86_400)] | None = None
    # 저장된 분석을 쓰지 않고 영상을 다시 읽습니다(유료).
    refresh: bool = False


class Video(VideoLink):
    kind: Literal["video"]


class Playback(Action):
    """브라우저 플레이어가 보고하는 재생 위치입니다. 영상 화면이나 소리는 받지 않습니다."""
    video_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{11}$")]
    current_time_sec: Annotated[float, Field(ge=0, le=86_400)]
    duration_sec: Annotated[float, Field(ge=0, le=86_400)] | None = None
    player_state: Literal["unstarted", "playing", "paused", "buffering", "ended", "cued", "closed"]
    playback_rate: Annotated[float, Field(gt=0, le=4)] = 1
    device_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
    title: Annotated[str, StringConstraints(max_length=200, strip_whitespace=True)] = ""
    captured_at: datetime | None = None
    snapshot: Literal["speech_started", "manual"] | None = None


class SceneQuestion(Action):
    # current_frame: 화면 프레임으로 분석(기본), current_scene: 프레임 없이 YouTube 영상 구간으로 분석
    analysis_mode: Literal["current_scene", "current_frame"] = "current_scene"
    frames: list[Frame] = Field(default_factory=list, max_length=3)
    snapshot_id: ShortID | None = None
    question: Annotated[str, StringConstraints(max_length=200, strip_whitespace=True)] = ""


class SceneEdit(Action):
    """AI가 찾은 장면 고치기(fix)·빼기(remove), 장소 빼기(hide), AI 결과로 되돌리기(restore)."""
    analysis_id: ShortID
    candidate_id: ShortID
    op: Operation
    scene_id: ShortID | None = None  # 비우고 fix를 보내면 장면을 새로 넣습니다.
    start_sec: Annotated[float, Field(ge=0, le=86_400)] | None = None
    end_sec: Annotated[float, Field(ge=0, le=86_400)] | None = None


class SaveVideoPlace(Action):
    kind: Literal["save_video_place"]
    analysis_id: ShortID
    candidate_id: ShortID
    place_id: ShortID | None = None  # 지점이 여럿인 후보에서 사용자가 고른 지도 장소


class Errand(Action):
    kind: Literal["request"]
    text: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    request_id: UUID
    share: Literal["eta", "status_only"] = "eta"


class ItemAction(Action):
    kind: Literal["cancel", "select"]
    item_id: ShortID


class DwellChoice(Action):
    kind: Literal["dwell_choice"]
    item_id: ShortID
    minutes: Minutes


class Decision(Action):
    kind: Literal["decision"]
    offer_id: ShortID
    version: PositiveVersion
    decision: DECISIONS


class Dwell(Action):
    kind: Literal["dwell"]
    visit_id: ShortID
    version: PositiveVersion
    op: Literal["set_total", "extend", "depart_in"]
    minutes: Minutes
    preview: bool


class Depart(Action):
    kind: Literal["depart"]
    visit_id: ShortID
    version: PositiveVersion


class Scene(Action):
    kind: Literal["scene"]
    scene: Literal["outbound", "return", "visit", "extend"]


class Traffic(Action):
    kind: Literal["traffic"]
    delay_min: Annotated[int, Field(ge=0, le=45)]


class Vehicle(Action):
    kind: Literal["vehicle"]
    stopped: bool


class Clock(Action):
    kind: Literal["clock"]
    running: bool


class Reset(Action):
    kind: Literal["reset"]


DemoAction = Annotated[Video | SaveVideoPlace | Errand | ItemAction | DwellChoice | Decision | Dwell | Depart | Scene | Traffic |
                       Vehicle | Clock | Reset, Field(discriminator="kind")]


def local_only(request: Request):
    if not request.client or request.client.host not in LOOPBACK:
        raise HTTPException(403, "길목 시뮬레이터는 로컬에서 열어 주세요.")


def require_role(actor: Actor, *allowed: str):
    if actor.role not in allowed:
        raise HTTPException(403, "이 역할에는 작업 권한이 없어요.")


def check_round(room: DemoRoom, round_id: str):
    if room.round_id != round_id:
        raise HTTPException(409, "새 시연 회차가 시작됐어요. 현재 화면을 확인해 주세요.")


def apply_action(room: DemoRoom, actor: Actor, action: DemoAction) -> dict | None:
    if isinstance(action, Video):
        require_role(actor, "family")
        if not room.add_video(action.url):
            return {"duplicate": True}
    elif isinstance(action, SaveVideoPlace):
        require_role(actor, "family")
        if not room.save_video_place(action.analysis_id, action.candidate_id, action.place_id):
            return {"duplicate": True}
    elif isinstance(action, Errand):
        require_role(actor, "family", "guest")
        if not room.add_request(action.text, str(action.request_id), actor, action.share):
            return {"duplicate": True}
    elif isinstance(action, ItemAction):
        item = room.item(action.item_id)
        if action.kind == "cancel":
            require_role(actor, "family", "guest")
            if item["owner"] != actor.id:
                raise HTTPException(404, "내 보관함에서 해당 항목을 찾을 수 없어요.")
            if item["status"] != "pending":
                raise HTTPException(409, "대기 중인 항목만 취소할 수 있어요.")
            item["status"] = "cancelled"
            room.recalculate()
        else:
            require_role(actor, "passenger")
            if not room.stopped or room.visit:
                raise HTTPException(409, "현재 경유지 후보를 선택할 수 없어요.")
            row = next((row for row in room.comparison if row["item_id"] == action.item_id), None)
            if not row or row["verdict"] not in {"chosen", "eligible"}:
                raise HTTPException(409, "조건을 충족한 후보만 선택할 수 있어요.")
            room.open_offer(row, selected=True)
    elif isinstance(action, DwellChoice):
        require_role(actor, "passenger", "driver")
        if not room.stopped or room.visit or not any(row["item_id"] == action.item_id for row in room.comparison):
            raise HTTPException(409, "정차 중인 현재 장면의 후보만 조정할 수 있어요.")
        room.item(action.item_id)["dwell_min"] = action.minutes
        room.recalculate()
    elif isinstance(action, Decision):
        require_role(actor, "driver")
        room.choose(action.offer_id, action.version, action.decision)
    elif isinstance(action, Dwell):
        require_role(actor, "driver", "passenger")
        if not action.preview:
            require_role(actor, "driver")
        view = room.edit_visit(action.visit_id, action.version, action.op, action.minutes, action.preview)
        if action.preview:
            return {"preview": view}
    elif isinstance(action, Depart):
        require_role(actor, "driver")
        visit = room.visit
        if not room.stopped or not visit or (visit["id"], visit["version"]) != (action.visit_id, action.version):
            raise HTTPException(409, "정차 상태와 최신 방문 정보를 확인해 주세요.")
        if visit["arrived_at"] is None or visit["departed_at"] is not None:
            raise HTTPException(409, "도착한 방문에서 한 번만 출발을 확인할 수 있어요.")
        visit["departed_at"] = room.now()
        visit["version"] += 1
        room.stopped = False
        room.notify_boundary()
    elif isinstance(action, Scene):
        require_role(actor, "presenter")
        room.advance(action.scene)
    elif isinstance(action, Traffic):
        require_role(actor, "presenter")
        if room.scene not in {"return", "visit", "extend"}:
            raise HTTPException(409, "귀갓길부터 교통 지연을 조작할 수 있어요.")
        if room.delay == action.delay_min:
            return {"duplicate": True}
        room.delay = action.delay_min
        room.recalculate()
        room.notify_boundary()
        if room.visit:
            room.visit["version"] += 1
    elif isinstance(action, Vehicle):
        require_role(actor, "presenter")
        if room.stopped == action.stopped:
            return {"duplicate": True}
        room.stopped = action.stopped
        room.recalculate()
    elif isinstance(action, Clock):
        require_role(actor, "presenter")
        if action.running and room.proposal:
            raise HTTPException(409, "운전자 응답을 기다리는 동안은 시계가 멈춰 있어요.")
        room.pause()
        if action.running:
            room.running_since = monotonic()
    elif isinstance(action, Reset):
        require_role(actor, "presenter")
        room.reset()
    room.emit()
    return None


def build_gilmok_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/gilmok", tags=["Gilmok local demo"])
    rooms: dict[str, DemoRoom] = {}
    recognizing = asyncio.Semaphore(2)
    video_searches = asyncio.Semaphore(3)
    # 음성 도구(Phase 3)도 같은 서비스를 쓰도록 라우터에 걸어 둡니다.
    scenes = router.scenes = SceneService(settings, video_searches)
    content = ContentRepository(settings)
    analyzer = VideoAnalyzer(settings, content)
    wishes = Wishlist(settings.project_path(settings.gilmok_wishlist_path))
    detours = DetourService(settings)
    edits = SceneEdits(settings.project_path(settings.gilmok_scene_edits_path))

    def get_room(room_id: str) -> DemoRoom:
        room = rooms.get(room_id)
        if not room:
            raise HTTPException(404, "시연 세션이 종료됐어요. 새 회차를 시작해 주세요.")
        room.touched = monotonic()
        return room

    def authenticate(room: DemoRoom, authorization: str) -> Actor:
        if not authorization.startswith("Bearer ") or not (actor := room.tokens.get(authorization[7:])):
            raise HTTPException(403, "이 시연 세션에 대한 권한이 없어요.")
        return actor

    @router.post("/sessions", status_code=201)
    async def create(request: Request):
        local_only(request)
        for room_id, room in list(rooms.items()):
            if monotonic() - room.touched > 7200:
                del rooms[room_id]
                room.changed.set()
        if len(rooms) >= 40:
            raise HTTPException(429, "열려 있는 시연 세션이 너무 많아요.")
        room = DemoRoom()
        room.items += await wishes.load(Providers(settings, request.app.state.http), analyzer.resolver)
        rooms[room.id] = room
        return {"id": room.id, "invite": room.invite, "roles": room.roles}

    @router.post("/sessions/{room_id}/join", status_code=201)
    async def join(room_id: str, payload: Join, request: Request):
        local_only(request)
        room = get_room(room_id)
        if not secrets.compare_digest(payload.invite.encode(), room.invite.encode()):
            raise HTTPException(403, "유효하지 않은 초대 링크예요.")
        if len(room.tokens) >= 40:
            raise HTTPException(429, "이 시연 세션의 참가 인원이 가득 찼어요.")
        return {"token": room.issue(Actor("guest", secrets.token_urlsafe(12)))}

    @router.get("/sessions/{room_id}")
    async def state(room_id: str, request: Request, authorization: Auth):
        local_only(request)
        room = get_room(room_id)
        return room.snapshot(authenticate(room, authorization))

    @router.post("/sessions/{room_id}/actions")
    async def mutate(room_id: str, action: DemoAction, request: Request, authorization: Auth):
        local_only(request)
        room = get_room(room_id)
        actor = authenticate(room, authorization)
        check_round(room, action.round_id)
        providers = Providers(settings, request.app.state.http)
        if isinstance(action, Scene) and action.scene == "return" and room.scene == "outbound" and actor.role == "presenter":
            # 귀갓길에 들어서기 전에 구해 두어야 첫 제안이 나중에 바뀌지 않습니다.
            await detours.prepare(room, providers, fresh=True)
            check_round(room, action.round_id)
        result = apply_action(room, actor, action)
        if isinstance(action, SaveVideoPlace) and not result:
            result = {"persisted": wishes.add(room.items[-1])}
        elif isinstance(action, ItemAction) and action.kind == "cancel" and room.item(action.item_id).get("video_place"):
            result = {"persisted": wishes.remove(room.item(action.item_id))}
        if isinstance(action, (SaveVideoPlace, Vehicle)) and room.scene == "return" and not room.visit:
            # 귀갓길에서 새로 찜했거나 앞서 길찾기에 실패한 곳만 다시 구합니다.
            if await detours.prepare(room, providers) and room.scene == "return" and not room.visit:
                room.recalculate()
                room.emit()
        return {"state": room.snapshot(actor), **(result or {})}

    @router.post("/sessions/{room_id}/video-analysis")
    async def video_analysis(room_id: str, payload: VideoQuestion, request: Request, authorization: Auth):
        local_only(request)
        room = get_room(room_id)
        actor = authenticate(room, authorization)
        require_role(actor, "family")
        check_round(room, payload.round_id)
        mode = payload.analysis_mode or settings.video_analysis_mode
        if payload.content_id:
            try:
                video = content.by_content_id(payload.content_id)
            except ContentError as error:
                raise HTTPException(500, str(error)) from error
            if not video:
                raise HTTPException(404, "콘텐츠 DB에 등록되지 않은 영상이에요.")
            identifier, link = video.video_id, video.video_url or ""
            if video.source_type == "file":
                mode = "precomputed"  # 파일 영상은 검수된 콘텐츠 DB로만 보여 줍니다.
        else:
            identifier = video_id(payload.url)
            if identifier is None or identifier == "DemoBakery1":
                raise HTTPException(422, "공개 YouTube 영상의 HTTPS 링크를 입력해 주세요.")
            link = youtube_url(identifier)
        previous = room.video_analysis
        if previous and previous["status"] == "processing":
            raise HTTPException(409, "이 영상의 장소를 확인하고 있어요. 결과를 기다려 주세요.")
        # 콘텐츠 DB는 검수 결과가 바뀔 수 있어 매번 다시 읽고, 유료 분석 결과만 같은 회차에서 다시 씁니다.
        if (not payload.refresh and previous and previous["video_id"] == identifier and previous["status"] == "ready" and previous["analysis_mode"] == mode
                and previous["result_source"] in {"live_ai", "public_info"} and not previous["metrics"].get("scenes_incomplete")):
            return previous
        if mode != "precomputed" and video_searches.locked():
            raise HTTPException(429, "영상 검색이 사용 중이에요. 잠시 후 다시 시도해 주세요.")

        analysis = {"id": uuid4().hex, "url": link, "video_id": identifier, "title": "",
                    "status": "processing", "candidates": [], "analysis_mode": mode, "result_source": None}
        room.video_analysis = analysis
        room.emit()
        try:
            if mode == "precomputed":
                result = await analyzer.run(request.app.state.http, identifier, mode)
            else:
                async with video_searches:
                    result = await analyzer.run(request.app.state.http, identifier, mode, payload.duration_sec, payload.refresh)
            check_round(room, payload.round_id)
            analysis = {**analysis, **result}
            room.video_found = result["candidates"]
            if result["result_source"] == "live_ai":
                analysis |= edits.apply(identifier, room.video_found)
        except VideoLookupError as error:
            analysis = {**analysis, "status": "error", "message": str(error)}
        finally:
            if room.round_id == payload.round_id:
                if analysis["status"] == "processing":
                    analysis = {**analysis, "status": "error", "message": "영상 장소 분석이 종료됐어요. 다시 시도해 주세요."}
                room.video_analysis = analysis
                room.emit()
        check_round(room, payload.round_id)
        return analysis

    @router.post("/sessions/{room_id}/scene-edits")
    async def edit_scene(room_id: str, payload: SceneEdit, request: Request, authorization: Auth):
        """AI가 찾은 장면을 사용자가 고칩니다. 영상을 다시 분석하지 않습니다."""
        local_only(request)
        room = get_room(room_id)
        require_role(authenticate(room, authorization), "family")
        check_round(room, payload.round_id)
        analysis = room.video_analysis
        if not analysis or analysis["id"] != payload.analysis_id or analysis["status"] != "ready" or analysis["result_source"] != "live_ai":
            raise HTTPException(409, "AI가 분석한 지금 영상의 장면만 고칠 수 있어요.")
        found = next((place for place in room.video_found if place["id"] == payload.candidate_id), None)
        if not found:
            raise HTTPException(404, "해당 장소 후보를 찾지 못했어요.")
        window = None if payload.start_sec is None or payload.end_sec is None else (payload.start_sec, payload.end_sec)
        try:
            edits.change(analysis["video_id"], found, payload.op, scene_id=payload.scene_id, window=window,
                         duration=analysis["metrics"].get("duration_sec"))
        except EditError as error:
            raise HTTPException(422, str(error)) from error
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise HTTPException(500, "수정한 내용을 파일에 저장하지 못했어요. 잠시 후 다시 시도해 주세요.") from error
        room.video_analysis = {**analysis, **edits.apply(analysis["video_id"], room.video_found)}
        edited = next((place for place in room.video_analysis["candidates"] if place["id"] == payload.candidate_id), None)
        saved = room.sync_video_place(edited) if edited else None
        persisted = wishes.update(saved) if saved else None
        room.emit()
        return {"analysis": room.video_analysis, "wish_updated": bool(saved), "persisted": persisted}

    @router.post("/sessions/{room_id}/playback")
    async def playback(room_id: str, payload: Playback, request: Request, authorization: Auth):
        local_only(request)
        room = get_room(room_id)
        require_role(authenticate(room, authorization), "family")
        check_round(room, payload.round_id)
        if payload.video_id == "DemoBakery1":
            raise HTTPException(422, "공개 YouTube 영상을 열어 주세요.")
        if payload.player_state == "closed":
            if room.playback and room.playback["device_id"] == payload.device_id:
                room.playback = None
                room.scene_timeline = None
                room.emit()
            return {"playback": None, "snapshot": None}
        duration = payload.duration_sec or None
        context = {
            "video_id": payload.video_id, "video_url": youtube_url(payload.video_id), "title": payload.title,
            "current_time_sec": round(min(payload.current_time_sec, duration or payload.current_time_sec), 1),
            "duration_sec": duration, "player_state": payload.player_state, "playback_rate": payload.playback_rate,
            "device_id": payload.device_id, "room_id": room.id, "round_id": room.round_id,
            "captured_at": payload.captured_at.isoformat() if payload.captured_at else None,
        }
        changed = room.update_playback(context)
        if (room.scene_timeline or {}).get("video_id") not in {None, payload.video_id}:
            room.scene_timeline, changed = None, True
        # 영상을 열면 장소 타임라인을 백그라운드로 만들고, 이미 있으면 회차 상태에 붙입니다.
        changed = scenes.timelines.watch(room, context, request.app.state.http) or changed
        snapshot = room.capture_playback(payload.snapshot) if payload.snapshot else None
        if changed:
            room.emit()
        return {"playback": context, "snapshot": snapshot}

    @router.post("/sessions/{room_id}/scene-analysis")
    async def scene_analysis(room_id: str, payload: SceneQuestion, request: Request, authorization: Auth):
        local_only(request)
        room = get_room(room_id)
        require_role(authenticate(room, authorization), "family")
        check_round(room, payload.round_id)
        if payload.snapshot_id:
            snapshot = room.playback_snapshots.get(payload.snapshot_id)
            if not snapshot:
                raise HTTPException(409, "질문한 장면 정보가 만료됐어요. 영상을 재생한 상태에서 다시 물어봐 주세요.")
        else:
            snapshot = room.capture_playback("manual")
            if not snapshot:
                raise HTTPException(409, "재생 중인 영상이 없어요. 먼저 길목에서 영상을 열어 주세요.")
        try:
            frames = decode_frames(payload.frames) if payload.analysis_mode == "current_frame" else None
            result = await scenes.analyze(room, payload.round_id, snapshot, payload.question, request.app.state.http, frames)
        except SceneError as error:
            raise HTTPException(error.status, error.detail) from error
        check_round(room, payload.round_id)
        return result

    @router.post("/sessions/{room_id}/assistant", status_code=201, response_class=Response)
    async def assistant(room_id: str, round_id: ShortID, request: Request, authorization: Auth):
        local_only(request)
        room = get_room(room_id)
        require_role(authenticate(room, authorization), "driver")
        check_round(room, round_id)
        if not settings.api_key_configured:
            raise HTTPException(503, "자비스 음성을 사용하려면 서버에 OpenAI API 키가 필요해요.")
        offer = await read_sdp_offer(request)
        try:
            call = await create_call(request.app.state.http, settings, offer, instructions=GILMOK_INSTRUCTIONS)
        except RealtimeError as error:
            raise HTTPException(error.status, error.detail) from error
        check_round(room, round_id)
        agents = request.app.state.agents
        token = await agents.attach(call.call_id, gilmok=GilmokAssistant(room, round_id)) if call.call_id else None
        if not token:
            raise HTTPException(502, "자비스에 이 길목 회차를 연결하지 못했어요. 다시 시도해 주세요.")
        if room.round_id != round_id:
            await agents.close(token)
            check_round(room, round_id)
        return Response(call.answer, status_code=201, media_type="application/sdp", headers={
            "Cache-Control": "no-store", "X-Jarvis-Agent-Session": token, "X-Jarvis-Agent-Mode": "live",
        })

    @router.post("/sessions/{room_id}/voice")
    async def voice(room_id: str, round_id: ShortID, offer_id: ShortID, version: PositiveVersion,
                    request: Request, authorization: Auth):
        local_only(request)
        room = get_room(room_id)
        actor = authenticate(room, authorization)
        require_role(actor, "driver")
        check_round(room, round_id)
        room.check_offer(offer_id, version)
        if request.headers.get("content-type") != "application/octet-stream":
            raise HTTPException(415, "16kHz PCM 오디오 형식이 필요해요.")
        if not wake_available(settings):
            raise HTTPException(503, "로컬 한국어 음성 모델을 사용할 수 없어요. 화면 버튼으로 답해 주세요.")
        audio = bytearray()
        async for chunk in request.stream():
            if len(audio) + len(chunk) > MAX_VOICE_BYTES:
                raise HTTPException(413, "음성 응답은 6초까지만 들을 수 있어요.")
            audio.extend(chunk)
        if len(audio) < SAMPLE_RATE // 4 or len(audio) % 2:
            raise HTTPException(422, "짧게 ‘응’ 또는 ‘아니’라고 말해 주세요.")
        if recognizing.locked():
            raise HTTPException(503, "음성 모델을 사용 중이에요. 잠시 뒤 다시 시도해 주세요.")

        def recognize():
            recognizer = open_recognizer(settings)
            recognizer.AcceptWaveform(bytes(audio))
            return json.loads(recognizer.FinalResult()).get("text", "")

        async with recognizing:
            try:
                transcript = await run_in_threadpool(recognize)
            except RuntimeError as exc:
                raise HTTPException(503, "음성 모델을 열 수 없어요. 화면 버튼으로 답해 주세요.") from exc
        decision = classify_approval(transcript)
        if decision is None:
            raise HTTPException(422, "승인이나 거절로 인식하지 못했어요. 화면 버튼으로도 답할 수 있어요.")
        check_round(room, round_id)
        room.choose(offer_id, version, decision)
        room.emit()
        return {"state": room.snapshot(actor), "transcript": transcript}

    @router.websocket("/sessions/{room_id}/stream")
    async def stream(websocket: WebSocket, room_id: str):
        if not is_local_websocket(websocket) or room_id not in rooms:
            await websocket.close(code=1008)
            return
        room = rooms[room_id]
        await websocket.accept()
        receiver = None
        changed = None
        try:
            cursor = Cursor.model_validate(await asyncio.wait_for(websocket.receive_json(), timeout=5))
            actor = authenticate(room, f"Bearer {cursor.token}")
            room.touched = monotonic()
            # Replay revision markers only. A role-filtered snapshot supplies the current content.
            if cursor.round_id == room.round_id and 0 <= room.seq - cursor.seq <= 500:
                for seq in range(cursor.seq + 1, room.seq + 1):
                    await websocket.send_json({"type": "state.changed", "round_id": cursor.round_id, "seq": seq})
            receiver = asyncio.create_task(websocket.receive())
            while room_id in rooms:
                event = room.changed
                await websocket.send_json({"type": "snapshot", "state": room.snapshot(actor)})
                changed = asyncio.create_task(event.wait())
                timeout = 2 if room.running_since is not None and actor.role in {"driver", "passenger", "presenter"} else None
                complete, _ = await asyncio.wait({receiver, changed}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                if not changed.done():
                    changed.cancel()
                if receiver in complete:
                    if receiver.result()["type"] != "websocket.disconnect":
                        await websocket.close(code=1008)
                    return
            await websocket.close(code=1001)
        except WebSocketDisconnect:
            return
        except (ValueError, HTTPException, TimeoutError):
            await websocket.close(code=1008)
        finally:
            for task in (receiver, changed):
                if task and not task.done():
                    task.cancel()

    return router
