"""소리 만들기 엔진. synthesize(text) -> MP3 바이트 뒤에 가짜 엔진과 (구현 전) 실제 엔진 어댑터를 둔다.

- 제한 시간(config.ENGINE_TIMEOUT_S=0.6초)은 service가 asyncio.wait_for로 건다. 실제 어댑터는 스레드에서 표준 라이브러리로
  부를 때 같은 마감 시각까지만 읽어야 한다(stt/engine.py와 같은 방식, dev-a-rules 통합 규칙 14).
- 문장 글·소리·키·요청과 응답 본문은 기록하지 않는다. 실패는 이유 코드만(TtsEngineError의 메시지).
"""

import asyncio
from typing import Protocol

from tts import config


class TtsEngineError(Exception):
    """엔진 실패. 메시지는 이유 코드뿐이다(fake_failed·not_implemented·http_429 등)."""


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


class OpenAiTtsEngine:
    """OpenAI gpt-4o-mini-tts. 구현 전.

    - 호출 모양(키트 기준): POST api.openai.com/v1/audio/speech, 본문 model·input(4096자 이하)·voice·instructions·
      response_format=mp3. 응답은 소리 조각을 흘려보낸다.
    - 키: 환경 변수 OPENAI_API_KEY만(STT와 같은 키).
    - 메모: 문서상 gpt-4o-mini-tts는 2027-01-06 종료 예정이다. [확인 필요] 시연 뒤 장기 선택 전에 바꿀 모델.
    - [확인 필요] 한국어에 맞는 음성(키트 기본 marin·cedar)과 0.6초 안에 끝나는지.
    """

    name = "openai"

    async def synthesize(self, text: str) -> bytes:
        raise TtsEngineError("not_implemented")


def make(name: str) -> TtsEngine:
    """config.engine()이 고른 이름의 엔진. 지금은 fake만 고를 수 있다(config.ENGINES)."""
    if name == "fake":
        return FakeEngine()
    raise ValueError("고를 수 없는 TTS 엔진: " + name)
