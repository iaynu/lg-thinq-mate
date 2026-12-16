"""소리 만들기 엔진. synthesize(text) -> MP3 바이트 뒤에 가짜 엔진, OpenAI 엔진, (구현 전) Google 어댑터를 둔다.

- 제한 시간(config.engine_timeout_s, 기본 0.6초)은 service가 asyncio.wait_for로 건다. OpenAI 어댑터는 스레드 풀에서
  표준 라이브러리로 부르고, 스레드 안에서도 같은 마감 시각까지만 읽는다(stt/engine.py와 같은 방식, 통합 규칙 14).
- 엔진에 보내는 글은 발음 표기 변환(speak.py)을 거친 글이다. 원문 text는 캐시 키·로그에 그대로 쓴다.
- 문장 글·소리·키·요청과 응답 본문은 기록하지 않는다. 실패는 이유 코드만(TtsEngineError의 메시지).
"""

import asyncio
import http.client
import json
import os
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional, Protocol

from tts import config, speak

OPENAI_HOST, OPENAI_PATH = "api.openai.com", "/v1/audio/speech"
OPENAI_MODEL = "gpt-4o-mini-tts"  # 모델 이름은 설정이 아니라 코드 상수다(음성·지시문만 설정으로 뺀다)
OPENAI_KEY_ENV = "OPENAI_API_KEY"
MAX_AUDIO_BYTES = 4 * 1024 * 1024  # 문장 하나의 소리 상한(300자 MP3는 수백 KB 안이다)
POOL_SIZE = 2

_POOL = ThreadPoolExecutor(max_workers=POOL_SIZE, thread_name_prefix="tts")


class TtsEngineError(Exception):
    """엔진 실패. 메시지는 이유 코드뿐이다(fake_failed·no_key·timeout·http_429 등)."""


class TtsEngine(Protocol):
    name: str

    async def synthesize(self, text: str) -> bytes:
        """문장 하나를 MP3(audio/mpeg) 바이트로. 실패는 TtsEngineError. 제한 시간은 부르는 쪽이 건다."""
        ...


# --- 가짜 엔진(TTS_ENGINE=fake) ---------------------------------------------------------------
# 키 없이 무음 MP3를 만든다. Android 왕복(speech_url 받기·재생) 확인용이고 서버 실행에서도 고를 수 있다.
# TTS_FAKE_RESULT=ok|failed, TTS_FAKE_DELAY_MS(지연). 길이는 글자 수에 비례한다(내용은 늘 무음).

# MPEG-1 Layer III, 128kbps, 44.1kHz, 모노, 패딩 없음: 한 프레임 417바이트(약 26ms). 머리 4바이트 뒤가 모두 0이면 무음이다.
_SILENT_FRAME = b"\xff\xfb\x90\xc4" + b"\x00" * 413


def silent_mp3(chars: int) -> bytes:
    return _SILENT_FRAME * (4 + 2 * max(0, chars))


class FakeEngine:
    name = "fake"

    async def synthesize(self, text: str) -> bytes:
        delay = config.fake_delay_s()
        if delay:
            await asyncio.sleep(delay)  # 스레드를 쓰지 않는다(제한 시간에 끊으면 바로 멈춘다)
        if config.fake_result() == "failed":
            raise TtsEngineError("fake_failed")
        return silent_mp3(len(text))


# --- OpenAI(TTS_ENGINE=openai) ----------------------------------------------------------------
# 호출 모양은 tools/tts-test-kit/engines/openai_tts.py(청취 키트)와 같다. 응답은 MP3 바이트 전체를 읽는다.

PostFn = Callable[[bytes, str, float], bytes]  # (본문, 키, 마감 시각(time.monotonic)) -> 응답 바이트


def build_body(spoken: str, voice: str, instructions: str) -> bytes:
    """요청 본문(JSON). 지시문이 빈 글이면 보내지 않는다. spoken은 이미 발음 표기를 거친 글이다."""
    payload = {"model": OPENAI_MODEL, "input": spoken, "voice": voice, "response_format": "mp3"}
    if instructions:
        payload["instructions"] = instructions
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def check_audio(raw: bytes) -> bytes:
    """MP3처럼 보이는지만 본다(ID3 머리 또는 프레임 동기). 아니면 bad_response."""
    if not raw:
        raise TtsEngineError("empty")
    if len(raw) > MAX_AUDIO_BYTES:
        raise TtsEngineError("too_large")
    if raw[:3] != b"ID3" and raw[:1] != b"\xff":
        raise TtsEngineError("bad_response")
    return raw


def _left(deadline: float) -> float:
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TtsEngineError("timeout")
    return seconds


def _post_http(body: bytes, key: str, deadline: float) -> bytes:
    """OpenAI에 한 번만 보낸다(재시도 없음). 마감 시각을 넘으면 timeout. 리다이렉트는 따라가지 않는다(http.client)."""
    connection = http.client.HTTPSConnection(OPENAI_HOST, timeout=_left(deadline), context=ssl.create_default_context())
    try:
        connection.request("POST", OPENAI_PATH, body=body, headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
        })
        response = connection.getresponse()
        if response.status != 200:
            raise TtsEngineError("http_%d" % response.status)
        chunks, size = [], 0
        while True:
            if connection.sock is not None:
                connection.sock.settimeout(_left(deadline))
            piece = response.read1(65536)
            if not piece:
                break
            size += len(piece)
            if size > MAX_AUDIO_BYTES:
                raise TtsEngineError("too_large")
            chunks.append(piece)
        return b"".join(chunks)
    except socket.timeout:
        raise TtsEngineError("timeout") from None
    except (OSError, http.client.HTTPException):
        raise TtsEngineError("network") from None
    finally:
        connection.close()


def _key() -> str:
    return (os.environ.get(OPENAI_KEY_ENV) or "").strip()


class OpenAiTtsEngine:
    """OpenAI gpt-4o-mini-tts(음성·말투 지시문은 설정). 키는 환경 변수 OPENAI_API_KEY에서만 읽는다.

    post: 테스트에서 가짜 호출로 바꾼다. timeout_s: 기본은 config.engine_timeout_s()(턴용 0.6초). 미리 만들기는 더 길게 준다.
    """

    name = "openai"

    def __init__(self, post: Optional[PostFn] = None, timeout_s: Optional[float] = None) -> None:
        self._post = post
        self._timeout = timeout_s

    async def synthesize(self, text: str) -> bytes:
        key = _key()
        if not key:
            raise TtsEngineError("no_key")
        timeout = self._timeout if self._timeout is not None else config.engine_timeout_s()
        body = build_body(speak.to_speech_text(text), config.openai_voice(), config.openai_instructions())
        post = self._post or _post_http
        future = _POOL.submit(post, body, key, time.monotonic() + timeout)
        try:
            raw = await asyncio.wait_for(asyncio.wrap_future(future), timeout + 0.2)
        except asyncio.TimeoutError:
            raise TtsEngineError("timeout") from None  # 줄을 서서 마감 시각까지 시작하지 못한 경우
        return check_audio(raw)


# --- 실제 엔진 어댑터(구현 전, 인터페이스만) -----------------------------------------------------
# 호출 모양은 tools/tts-test-kit/engines/(PR #59)에서 읽었다. 엔진 선정과 첫 실제 호출은 주인이 청취 테스트 뒤에 정한다.


class GoogleChirpEngine:
    """Google Cloud Text-to-Speech, Chirp 3: HD(ko-KR). 구현 전.

    - 호출 모양(키트 기준): POST texttospeech.googleapis.com/v1/text:synthesize, 본문 input.text,
      voice.languageCode=ko-KR·voice.name=ko-KR-Chirp3-HD-<이름>, audioConfig.audioEncoding=MP3. 응답 audioContent(base64).
    - 키: 환경 변수 GOOGLE_API_KEY 또는 GOOGLE_ACCESS_TOKEN만. [확인 필요] API 키로 Chirp 3 HD를 부를 수 있는지.
    - [확인 필요] REST 주소·JSON 이름(camelCase)은 공식 페이지에 없어 알려진 모양을 따랐다.
    - [확인 필요] 0.6초 안에 끝나는지. REST는 응답 전체가 와야 하므로 첫 소리가 늦다. StreamingSynthesize를 쓸지 정한다.
    - [확인 필요] ko-KR에서 되는 음성 이름(키트 기본 Kore·Charon).
    """

    name = "google"

    async def synthesize(self, text: str) -> bytes:
        raise TtsEngineError("not_implemented")


def make(name: str) -> TtsEngine:
    """config.engine()이 고른 이름의 엔진(config.ENGINES)."""
    if name == "fake":
        return FakeEngine()
    if name == "openai":
        return OpenAiTtsEngine()
    raise ValueError("고를 수 없는 TTS 엔진: " + name)
