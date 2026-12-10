"""/v1/ws: 녹화한 WS 이벤트(fixtures/ws/<이름>.jsonl)를 순서대로 보낸다.

접속: /v1/ws?session_id=<세션>&replay=<이름, 기본 demo02>&interval_ms=<이벤트 간격, 기본 0>
녹화 파일의 session_id와 seq는 버리고 접속한 세션과 새 순번으로 바꾼다. 순번은 재접속해도 계속 오른다.
"""

import asyncio
import json
from collections import defaultdict
from typing import Dict, List

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter

from app.fixtures import FIXTURES_DIR
from schemas import CONTRACT_VERSION, WsEvent

router = APIRouter()
ws_event = TypeAdapter(WsEvent)
_seq: Dict[str, int] = defaultdict(int)


def recordings() -> List[str]:
    return sorted(p.stem for p in (FIXTURES_DIR / "ws").glob("*.jsonl"))


def next_event(raw: dict, session_id: str):
    _seq[session_id] += 1
    return ws_event.validate_python(
        {**raw, "session_id": session_id, "seq": _seq[session_id], "contract_version": CONTRACT_VERSION}
    )


@router.websocket("/v1/ws")
async def events(websocket: WebSocket) -> None:
    session_id = websocket.query_params.get("session_id")
    name = websocket.query_params.get("replay", "demo02")
    interval = websocket.query_params.get("interval_ms", "0")
    if not session_id or name not in recordings() or not interval.isdecimal():
        await websocket.close(code=1008)
        return
    websocket.state.session_id = session_id
    await websocket.accept()
    try:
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
