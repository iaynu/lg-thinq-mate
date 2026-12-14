"""받아쓰기 엔진. transcribe(wav, hints) 뒤에 OpenAI(gpt-transcribe)와 가짜 엔진을 둔다.

- OpenAI는 표준 라이브러리로 multipart를 직접 만든다(새 실행 의존성 없음). nlu/openai_client.py와 같은 방식이지만
  그 파일은 고치지 않고 STT 전용 스레드 풀(2개)과 연결을 따로 둔다.
- 스레드 안에서도 같은 마감 시각까지만 읽는다. 다시 보내기(재시도)는 없다.
- 오디오·받아쓴 글·힌트·키·요청과 응답 본문은 기록하지 않는다. 실패는 이유 코드만 남긴다.
"""

import asyncio
import http.client
import json
import socket
import ssl
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from stt import config

HOST, PATH = "api.openai.com", "/v1/audio/transcriptions"
MAX_RESPONSE_BYTES = 64 * 1024
MAX_IDLE_S = 60.0  # 이보다 오래 쉰 연결은 쓰지 않는다 [실제 호출로 확인 필요]
POOL_SIZE = 2

_POOL = ThreadPoolExecutor(max_workers=POOL_SIZE, thread_name_prefix="stt")
_LOCK = threading.Lock()
_IDLE: List[Tuple[http.client.HTTPConnection, float]] = []


class SttEngineError(Exception):
    """엔진 실패. 메시지는 이유 코드뿐이다(timeout·network·http_429·bad_response 등)."""


@dataclass
class Transcript:
    text: str
    noisy: bool = False
    billed_s: Optional[float] = None  # 응답 usage가 초 단위일 때 그 값


# --- OpenAI ------------------------------------------------------------------------------


def _alive(connection: http.client.HTTPConnection) -> bool:
    try:
        connection.sock.settimeout(0)
        connection.sock.recv(1)
    except (BlockingIOError, ssl.SSLWantReadError):
        return True
    except OSError:
        return False
    return False


def _take() -> Optional[http.client.HTTPConnection]:
    while True:
        with _LOCK:
            if not _IDLE:
                return None
            connection, since = _IDLE.pop()
        if time.monotonic() - since < MAX_IDLE_S and _alive(connection):
            return connection
        connection.close()


def close_idle() -> None:
    with _LOCK:
        connections = [connection for connection, _ in _IDLE]
        _IDLE.clear()
    for connection in connections:
        connection.close()


def multipart(fields: Sequence[Tuple[str, str]], wav: bytes) -> Tuple[bytes, str]:
    """(본문, Content-Type). 배열 칸은 이름 뒤에 []를 붙여 되풀이한다 [확인 필요: 첫 실제 호출로 확인]."""
    boundary = "stt-" + uuid.uuid4().hex
    parts: List[bytes] = []
    for name, value in fields:
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n' % (boundary, name)).encode()
                     + value.encode("utf-8") + b"\r\n")
    parts.append(('--%s\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
                  'Content-Type: audio/wav\r\n\r\n' % boundary).encode() + wav + b"\r\n")
    parts.append(("--%s--\r\n" % boundary).encode())
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


def request_fields(hints: Sequence[str], prompt: str, model: str) -> List[Tuple[str, str]]:
    """보내는 칸. languages는 gpt-transcribe 전용 배열이라 단수 language와 같이 보내지 않는다."""
    fields = [("model", model), ("response_format", "json"), ("languages[]", "ko")]
    if prompt:
        fields.append(("prompt", prompt))
    fields.extend(("keywords[]", hint) for hint in hints)
    return fields


def _post(body: bytes, content_type: str, key: str, deadline: float) -> bytes:
    """요청은 한 번만 보낸다. 끝까지 정상으로 읽은 연결만 다시 쓴다."""
    def left() -> float:
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise SttEngineError("timeout")
        return seconds

    connection, reusable = None, False
    try:
        left()
        connection = _take()
        if connection is None:
            # http.client는 리다이렉트를 따라가지 않아 인증 헤더가 다른 곳으로 가지 않는다.
            connection = http.client.HTTPSConnection(HOST, timeout=min(config.CONNECT_TIMEOUT_S, left()),
                                                     context=ssl.create_default_context())
            connection.auto_open = 0
            connection.connect()
        sock = connection.sock
        sock.settimeout(left())
        connection.request("POST", PATH, body=body,
                           headers={"Authorization": "Bearer " + key, "Content-Type": content_type})
        sock.settimeout(left())
        response = connection.getresponse()
        if response.status != 200:
            raise SttEngineError("http_%d" % response.status)
        chunks, size = [], 0
        while True:
            seconds = left()
            if sock.fileno() != -1:
                sock.settimeout(seconds)
            chunk = response.read1(65536)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise SttEngineError("too_large")
            chunks.append(chunk)
        if response.length:
            raise SttEngineError("network")
        response.close()
        reusable = not response.will_close and connection.sock is not None
        return b"".join(chunks)
    except socket.timeout:
        raise SttEngineError("timeout") from None
    except (OSError, http.client.HTTPException):
        raise SttEngineError("network") from None
    finally:
        if connection is not None:
            if reusable:
                with _LOCK:
                    _IDLE.append((connection, time.monotonic()))
            else:
                connection.close()


def parse_response(raw: bytes) -> Transcript:
    """응답 JSON에서 text와 usage(초 단위일 때)만 꺼낸다."""
    try:
        data: Dict[str, Any] = json.loads(raw)
        text = data["text"]
    except (ValueError, KeyError, TypeError):
        raise SttEngineError("bad_response") from None
    if not isinstance(text, str):
        raise SttEngineError("bad_response")
    usage = data.get("usage") if isinstance(data, dict) else None
    billed = None
    if isinstance(usage, dict) and usage.get("type") == "duration":
        seconds = usage.get("seconds")
        if isinstance(seconds, (int, float)) and seconds >= 0:
            billed = float(seconds)
    return Transcript(text=text, billed_s=billed)


async def openai_transcribe(wav: bytes, hints: Sequence[str], prompt: str, key: str, timeout_s: float,
                            model: str) -> Transcript:
    body, content_type = multipart(request_fields(hints, prompt, model), wav)
    future = _POOL.submit(_post, body, content_type, key, time.monotonic() + timeout_s)
    try:
        raw = await asyncio.wait_for(asyncio.wrap_future(future), timeout_s + 0.2)
    except asyncio.TimeoutError:
        raise SttEngineError("timeout") from None  # 줄을 서서 마감 시각까지 시작하지 못한 경우
    return parse_response(raw)


# --- 가짜 엔진(STT_ENGINE=fake) -------------------------------------------------------------
# 키 없이 정해진 결과를 돌려준다. Android 왕복 확인용이고 서버 실행에서도 고를 수 있다.
# STT_FAKE_RESULT=ok|noisy|empty|failed, STT_FAKE_TEXT(ok일 때 글, 기본 "응"), STT_FAKE_DELAY_MS(지연).


async def _fake_call(result: str, text: str, delay_s: float) -> Transcript:
    if delay_s:
        await asyncio.sleep(delay_s)  # 스레드를 쓰지 않아 STT 풀을 차지하지 않는다
    if result == "failed":
        raise SttEngineError("fake_failed")
    if result == "noisy":
        return Transcript(text="", noisy=True)
    return Transcript(text="" if result == "empty" else text)


async def fake_transcribe(timeout_s: float) -> Transcript:
    try:
        return await asyncio.wait_for(_fake_call(config.fake_result(), config.fake_text(), config.fake_delay_s()),
                                      timeout_s)
    except asyncio.TimeoutError:
        raise SttEngineError("timeout") from None
