"""/v1/ws: 녹화한 WS 이벤트(fixtures/ws/<이름>.jsonl)를 순서대로 보낸다.

접속: /v1/ws?session_id=<세션>&replay=<이름, 기본 demo02>&interval_ms=<이벤트 간격, 기본 0>
녹화 파일의 session_id와 seq는 버리고 접속한 세션과 새 순번으로 바꾼다. 순번은 재접속해도 계속 오른다.
replay=live면 녹화 대신 서버가 실제로 발행하는 이벤트(app/events.py)를 보낸다. 순번은 녹화와 같은 것을 쓴다.
"""

import asyncio
import json
from typing import List

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.events import bus
from app.fixtures import FIXTURES_DIR

router = APIRouter()
LIVE = "live"


def recordings() -> List[str]:
    return sorted(p.stem for p in (FIXTURES_DIR / "ws").glob("*.jsonl"))


def next_event(raw: dict, session_id: str):
    return bus.build(session_id, raw)


async def _live(websocket: WebSocket, session_id: str) -> None:
    queue = bus.subscribe(session_id)
    receiver = asyncio.ensure_future(websocket.receive())
    try:
        while True:
            getter = asyncio.ensure_future(queue.get())
            done, _ = await asyncio.wait({getter, receiver}, return_when=asyncio.FIRST_COMPLETED)
            if getter in done:
                await websocket.send_text(getter.result().model_dump_json())
            else:
                getter.cancel()
            if receiver in done:
                if receiver.result()["type"] == "websocket.disconnect":
                    return
                receiver = asyncio.ensure_future(websocket.receive())
    finally:
        receiver.cancel()
        bus.unsubscribe(session_id, queue)


def _same_side(session_id: str) -> bool:
    """통합 시연(app/scenario.py unified): 이 세션을 만든 쪽과 지금 접속한 경로의 쪽이 같은가(주인 기록이 없으면 참)."""
    from app import main
    from travel import demo_env

    owner = getattr(main.state, "owner", None)
    found = owner("session", session_id) if owner is not None else None
    return found is None or found == demo_env.side()


@router.websocket("/v1/ws")
async def events(websocket: WebSocket) -> None:
    session_id = websocket.query_params.get("session_id")
    name = websocket.query_params.get("replay", "demo02")
    interval = websocket.query_params.get("interval_ms", "0")
    if not session_id or (name != LIVE and name not in recordings()) or not interval.isdecimal():
        await websocket.close(code=1008)
        return
    if not _same_side(session_id):  # 통합 시연: 다른 쪽(기본/spec)이 만든 세션의 이벤트는 내주지 않는다
        await websocket.close(code=1008)
        return
    websocket.state.session_id = session_id
    await websocket.accept()
    try:
        if name == LIVE:
            await _live(websocket, session_id)
            return
        path = FIXTURES_DIR / "ws" / (name + ".jsonl")
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            await asyncio.sleep(int(interval) / 1000)
            event = next_event(json.loads(line), session_id)
            await websocket.send_text(event.model_dump_json())
        while True:  # 재생이 끝나도 클라이언트가 끊을 때까지 연결을 유지한다
            if (await websocket.receive())["type"] == "websocket.disconnect":
                return
    except WebSocketDisconnect:
        return
