import asyncio
import base64
import json
import logging
import re
from functools import cache
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from .config import Settings

logger = logging.getLogger(__name__)
SAMPLE_RATE = 16000
MAX_AUDIO_CHUNK = 4096
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
PRE_ROLL_BYTES = SAMPLE_RATE // 5 * 2
MAX_UTTERANCE_BYTES = SAMPLE_RATE * 12 * 2
END_SILENCE_SAMPLES = SAMPLE_RATE * 7 // 10
VOICE_RMS = 240


def wake_available(settings: Settings) -> bool:
    return (
        bool(settings.wake_word.strip())
        and (settings.wake_model_directory / "am" / "final.mdl").is_file()
        and find_spec("vosk") is not None
    )


def wake_pattern(wake_word: str) -> re.Pattern[str]:
    characters = "".join(wake_word.split())
    phrase = r"\s*".join(re.escape(character) for character in characters)
    return re.compile(rf"^\s*{phrase}(?:\s*야)?(?=$|[\s,.!?])", re.IGNORECASE)


def wake_command(transcript: str, pattern: re.Pattern[str]) -> str | None:
    match = pattern.match(transcript)
    return transcript[match.end():].lstrip(" \t,.!?").strip() if match else None


@cache
def load_model(directory: Path):
    from vosk import Model, SetLogLevel

    SetLogLevel(-1)
    return Model(str(directory))


def open_recognizer(settings: Settings):
    from vosk import KaldiRecognizer

    return KaldiRecognizer(load_model(settings.wake_model_directory), SAMPLE_RATE)


class WakeDetector:
    def __init__(self, recognizer, pattern: re.Pattern[str]):
        self.recognizer = recognizer
        self.pattern = pattern
        self.audio = bytearray()
        self.pre_roll = b""
        self.quiet_samples = 0

    def accept(self, chunk: bytes) -> str | None:
        samples = memoryview(chunk).cast("h")
        voiced = sum(sample * sample for sample in samples) >= len(samples) * VOICE_RMS**2
        if not self.audio:
            if not voiced:
                self.pre_roll = (self.pre_roll + chunk)[-PRE_ROLL_BYTES:]
                return None
            chunk = self.pre_roll + chunk
            self.pre_roll = b""

        self.audio.extend(chunk)
        self.quiet_samples = 0 if voiced else self.quiet_samples + len(samples)
        completed = self.recognizer.AcceptWaveform(chunk)
        if not completed and self.quiet_samples < END_SILENCE_SAMPLES and len(self.audio) < MAX_UTTERANCE_BYTES:
            return None

        result = self.recognizer.Result() if completed else self.recognizer.FinalResult()
        command = wake_command(json.loads(result).get("text", ""), self.pattern)
        # 호출어와 명령을 함께 말했으면 전사 대신 같은 발화의 원본을 WebRTC로 재전송합니다.
        audio = base64.b64encode(self.audio).decode("ascii") if command else ""
        self.recognizer.Reset()
        self.audio.clear()
        self.quiet_samples = 0
        return None if command is None else audio


def is_local_websocket(websocket: WebSocket) -> bool:
    try:
        origin = urlsplit(websocket.headers.get("origin", ""))
    except ValueError:
        return False
    client = websocket.client
    return (
        origin.scheme in {"http", "https"}
        and origin.hostname in LOOPBACK
        and client is not None
        and client.host in LOOPBACK
    )


async def listen_for_wake(websocket: WebSocket, settings: Settings):
    if not is_local_websocket(websocket):
        await websocket.close(code=1008)
        return

    await websocket.accept()
    if not wake_available(settings):
        await websocket.send_json({"type": "error", "detail": "로컬 한국어 호출어 모델이 준비되지 않았습니다."})
        await websocket.close(code=1011)
        return

    try:
        recognizer = await run_in_threadpool(open_recognizer, settings)
    except RuntimeError:
        logger.exception("The local wake recognizer could not load its model")
        await websocket.send_json({"type": "error", "detail": "호출어 모델을 열 수 없습니다. 모델 설치를 확인해 주세요."})
        await websocket.close(code=1011)
        return

    detector = WakeDetector(recognizer, wake_pattern(settings.wake_word))
    try:
        await websocket.send_json({"type": "ready"})
        while True:
            message = await asyncio.wait_for(websocket.receive(), timeout=10)
            if message["type"] == "websocket.disconnect":
                return
            chunk = message.get("bytes")
            if not chunk or len(chunk) > MAX_AUDIO_CHUNK or len(chunk) % 2:
                await websocket.close(code=1003)
                return
            audio = await run_in_threadpool(detector.accept, chunk)
            if audio is not None:
                await websocket.send_json({"type": "detected", "audio": audio})
                await websocket.close()
                return
    except WebSocketDisconnect:
        return
    except TimeoutError:
        await websocket.close(code=1001)
