"""OpenAI Responses API 호출 한 번. 표준 라이브러리만 쓴다(새 실행 의존성 없음).

- 키는 환경변수 OPENAI_API_KEY, 모델은 OPENAI_NLU_MODEL(없으면 DEFAULT_MODEL). 부를 때마다 읽는다.
- 동기 호출은 전용 스레드에서 돌아 이벤트 루프를 막지 않는다. 기다리는 쪽이 시간 초과·취소로 떠나도 스레드는
  바로 멈추지 못하므로, 스레드 안에서도 같은 마감 시각까지만 읽는다(dev-a-rules 14번).
- TLS 연결을 다시 맺지 않도록 잘 끝난 연결을 남겨 다음 호출에 쓴다. 다시 보내기(재시도)는 없다.
- 오류 내용·응답 본문·키·발화는 기록하지 않는다.
"""

import asyncio
import http.client
import json
import os
import socket
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

KEY_ENV = "OPENAI_API_KEY"
MODEL_ENV = "OPENAI_NLU_MODEL"
DEFAULT_MODEL = "gpt-6-luna"  # 실제 호출 측정(3단계) 뒤에 확정한다
HOST, PATH = "api.openai.com", "/v1/responses"
MAX_RESPONSE_BYTES = 256 * 1024
MAX_IDLE_S = 60.0  # 이보다 오래 쉰 연결은 중간 장비가 말없이 끊었을 수 있어 쓰지 않는다 [실제 호출로 확인 필요]

_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="nlu-llm")
_LOCK = threading.Lock()
_IDLE: List[Tuple[http.client.HTTPConnection, float]] = []  # (쉬는 연결, 쉬기 시작한 때). 스레드 수보다 많아지지 않는다


class LLMError(Exception):
    """호출 실패. 메시지는 이유 코드뿐이다."""


def api_key() -> Optional[str]:
    return os.environ.get(KEY_ENV, "").strip() or None


def model() -> str:
    return os.environ.get(MODEL_ENV, "").strip() or DEFAULT_MODEL


def _alive(connection: http.client.HTTPConnection) -> bool:
    """쉬던 연결을 아직 쓸 수 있는가. 서버가 닫았거나 읽지 않은 것이 남아 있으면 False."""
    try:
        connection.sock.settimeout(0)
        connection.sock.recv(1)
    except (BlockingIOError, ssl.SSLWantReadError):
        return True
    except OSError:
        return False
    return False


def _take() -> Optional[http.client.HTTPConnection]:
    """쉬는 연결 하나를 꺼낸다(가장 최근 것). 꺼낸 연결은 한 스레드만 쓴다."""
    while True:
        with _LOCK:
            if not _IDLE:
                return None
            connection, since = _IDLE.pop()
        if time.monotonic() - since < MAX_IDLE_S and _alive(connection):
            return connection
        connection.close()


def _give_back(connection: http.client.HTTPConnection) -> None:
    with _LOCK:
        _IDLE.append((connection, time.monotonic()))


def close_idle() -> None:
    """쉬는 연결을 모두 닫는다."""
    with _LOCK:
        connections = [connection for connection, _ in _IDLE]
        _IDLE.clear()
    for connection in connections:
        connection.close()


def _post(body: bytes, key: str, deadline: float) -> bytes:
    """요청은 한 번만 보낸다. 쉬던 연결이 끊겼는지는 보내기 전에만 확인하고, 보내기 시작한 뒤 실패하면
    서버가 이미 받았을 수 있으므로 다시 보내지 않는다. 끝까지 정상으로 읽은 연결만 다시 쓴다."""
    def left() -> float:
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise LLMError("timeout")
        return seconds

    connection, reusable = None, False
    try:
        seconds = left()
        connection = _take()
        if connection is None:
            # http.client는 리다이렉트를 따라가지 않아 인증 헤더가 다른 곳으로 가지 않는다.
            connection = http.client.HTTPSConnection(HOST, timeout=seconds, context=ssl.create_default_context())
            connection.auto_open = 0  # 끊긴 연결을 http.client가 알아서 다시 열지 않게 한다
            connection.connect()
        sock = connection.sock  # 응답이 Connection: close면 connection.sock이 비므로 따로 쥔다
        sock.settimeout(left())
        connection.request("POST", PATH, body=body,
                           headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        sock.settimeout(left())
        response = connection.getresponse()
        if response.status != 200:
            raise LLMError("http_%d" % response.status)
        chunks, size = [], 0
        while True:
            seconds = left()
            if sock.fileno() != -1:  # 마지막 조각까지 받은 뒤에는 이미 닫혀 있을 수 있다
                sock.settimeout(seconds)
            chunk = response.read1(65536)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise LLMError("too_large")
            chunks.append(chunk)
        if response.length:
            raise LLMError("network")  # 약속한 길이보다 일찍 끊겼다
        response.close()
        reusable = not response.will_close and connection.sock is not None
        return b"".join(chunks)
    except socket.timeout:
        raise LLMError("timeout") from None
    except (OSError, http.client.HTTPException):
        raise LLMError("network") from None
    finally:
        if connection is not None:
            if reusable:
                _give_back(connection)
            else:
                connection.close()


def output_text(raw: bytes) -> str:
    """Responses API 응답에서 글자 출력 하나를 꺼낸다. 끝나지 않았거나 거부했거나 여러 개면 실패."""
    try:
        data: Dict[str, Any] = json.loads(raw)
        status = data.get("status")
    except (ValueError, AttributeError):
        raise LLMError("bad_response") from None
    if status != "completed":
        raise LLMError("incomplete")
    parts = [part for item in data.get("output") or [] if item.get("type") == "message"
             for part in item.get("content") or []]
    if len(parts) != 1 or parts[0].get("type") != "output_text":
        raise LLMError("no_output")
    return parts[0]["text"]


async def complete(instructions: str, data: str, schema: Dict[str, Any], key: str, timeout_s: float) -> str:
    """지시문과 데이터를 따로 보내고 schema 모양의 JSON 글자를 돌려받는다."""
    request: Dict[str, Any] = {
        "model": model(),
        "input": [{"role": "system", "content": instructions}, {"role": "user", "content": data}],
        "text": {"format": {"type": "json_schema", "name": "intent", "strict": True, "schema": schema}},
        "max_output_tokens": 500,
        "store": False,
    }
    if request["model"] == DEFAULT_MODEL:
        # 추론 강도 기본값(medium)으로는 제한 시간과 출력 길이를 넘길 수 있다. 다른 모델은 이 항목을 받는지 몰라 뺀다.
        request["reasoning"] = {"effort": "none"}
    body = json.dumps(request, ensure_ascii=False).encode("utf-8")
    future = _POOL.submit(_post, body, key, time.monotonic() + timeout_s)
    return output_text(await asyncio.wrap_future(future))
