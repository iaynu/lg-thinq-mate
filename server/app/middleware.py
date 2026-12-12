"""모든 API 호출에 공통으로 하는 일: contract_version 헤더, 예상 못 한 오류 처리, MetricEvent 기록."""

import json
import logging
import uuid
from typing import Any, Dict

import stubs
from app import clock
from app.errors import error_response
from app.metrics import store
from schemas import CONTRACT_VERSION, ErrorCode, MetricEvent

logger = logging.getLogger("travel_mate")

VERSION_HEADER = (b"contract_version", CONTRACT_VERSION.encode())
INPUT_MODES = ("voice", "touch", "text")
MAX_BODY_FOR_METRICS = 256 * 1024  # 큰 본문은 이 크기를 넘으면 더 모으지 않는다


def _source() -> str:
    """이 호출이 거친 모듈 구현: 전부 stub이면 stub, 전부 진짜면 real, 섞이면 mixed."""
    try:
        stubbed = stubs.stubbed()
    except ValueError:
        return "unknown"
    if len(stubbed) == len(stubs.REAL_MODULES):
        return "stub"
    return "real" if not stubbed else "mixed"


class ContractMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        is_api = scope["path"].startswith("/v1/")
        state: Dict[str, Any] = scope.setdefault("state", {})
        body = bytearray()
        is_json = any(
            k == b"content-type" and v.startswith(b"application/json") for k, v in scope["headers"]
        )
        sent = {"status": None, "recorded": False, "first_response": None}

        async def receive_wrapper():
            message = await receive()
            if is_json and message["type"] == "http.request" and len(body) <= MAX_BODY_FOR_METRICS:
                body.extend(message.get("body", b""))
            return message

        async def send_wrapper(message):
            kind = message["type"]
            if kind in ("http.response.start", "websocket.accept"):
                message = {**message, "headers": [*message.get("headers", []), VERSION_HEADER]}
                sent["status"] = message.get("status", 101)
                if sent["first_response"] is None:
                    sent["first_response"] = clock.now()  # 응답이 실제로 시작되는 시각
                if kind == "websocket.accept" and is_api:
                    # 연결이 오래 유지되므로 접속 시점에 기록한다.
                    self._record(scope, state, body, 101, sent["first_response"])
                    sent["recorded"] = True
            elif kind == "websocket.close" and sent["status"] is None:
                sent["status"] = 403
            await send(message)

        try:
            await self.app(scope, receive_wrapper, send_wrapper)
        except Exception:
            logger.exception("unhandled error: %s", scope["path"])
            if scope["type"] != "http" or sent["status"] is not None:
                raise
            state["error_code"] = ErrorCode.INTERNAL.value
            response = error_response(ErrorCode.INTERNAL, "서버 내부 오류")
            await response(scope, receive, send_wrapper)
        finally:
            if is_api and not sent["recorded"]:
                self._record(scope, state, body, sent["status"] or 500, sent["first_response"])

    def _record(self, scope, state, body, status, first_response) -> None:
        try:
            data = json.loads(bytes(body)) if body else {}
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}

        def text(key):
            value = state.get(key) or data.get(key)
            return value if isinstance(value, str) else None

        route = scope.get("route")
        payload = {
            "method": scope.get("method", "WS"),
            "path": getattr(route, "path", scope["path"]),
            "status": status,
            "source": _source(),
        }
        if state.get("error_code"):
            payload["error_code"] = state["error_code"]
        input_mode = text("input_mode")
        if input_mode not in INPUT_MODES:
            input_mode = "touch"  # 입력 방식이 없는 API. MetricEvent에 '없음' 값이 없다
            payload["input_mode_assumed"] = True

        t_result = clock.now()
        store.add(
            MetricEvent(
                session_id=text("session_id") or "unknown",
                request_id=text("request_id") or str(uuid.uuid4()),
                type="api_call",
                input_mode=input_mode,
                simulated=scope["path"] == "/v1/demo/inject",
                result="ok" if status < 400 else "fail",
                t_first_response=first_response or t_result,
                t_result=t_result,
                payload=payload,
            )
        )
