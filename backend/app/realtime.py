import json
import logging
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, Request

from .config import Settings

logger = logging.getLogger(__name__)
MAX_OFFER_BYTES = 128 * 1024

CALLS_URL = "https://api.openai.com/v1/realtime/calls"
VOICE_VAD = {
    "type": "server_vad",
    "threshold": 0.5,
    "prefix_padding_ms": 300,
    "silence_duration_ms": 500,
    "create_response": True,
    "interrupt_response": True,
}
INSTRUCTIONS = (
    "당신은 한국어 음성 비서 자비스입니다. 자연스러운 한국어 존댓말로 대화하세요. "
    "듣기 쉬운 말로 핵심부터 짧게 답하세요. 사용자가 앞서 말한 내용을 대화에 반영하세요. "
    "발화 맨 앞의 비서 호출어는 부르는 말로 받아들이고 이어지는 요청에 답하세요. "
    "잘 들리지 않으면 한 가지씩 확인하세요. 접근할 수 없는 여행 데이터나 실행 결과를 만들지 마세요."
)


class RealtimeError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class RealtimeCall:
    answer: str
    call_id: str | None = None


async def read_sdp_offer(request: Request) -> str:
    media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if media_type != "application/sdp":
        raise HTTPException(415, "application/sdp 형식이 필요합니다.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_OFFER_BYTES:
            raise HTTPException(413, "SDP 요청 크기가 제한을 초과했습니다.")
        body.extend(chunk)
    try:
        offer = body.decode("utf-8")
    except UnicodeDecodeError as error:
        raise HTTPException(400, "SDP 요청을 읽을 수 없습니다.") from error
    if not offer.startswith(("v=0\r\n", "v=0\n")) or "\nm=audio " not in offer:
        raise HTTPException(400, "오디오가 포함된 SDP offer가 필요합니다.")
    return offer


def session_config(settings: Settings, instructions: str = INSTRUCTIONS) -> dict:
    return {
        "type": "realtime",
        "model": settings.openai_realtime_model,
        "instructions": instructions,
        "output_modalities": ["audio"],
        "max_output_tokens": 512,
        "audio": {
            "input": {
                "transcription": {"model": "gpt-4o-mini-transcribe", "language": "ko"},
                "turn_detection": VOICE_VAD,
            },
            "output": {"voice": settings.openai_realtime_voice},
        },
    }


async def create_call(client: httpx.AsyncClient, settings: Settings, offer: str, *, instructions: str = INSTRUCTIONS) -> RealtimeCall:
    try:
        upstream = await client.post(
            CALLS_URL,
            headers={"Authorization": f"Bearer {settings.openai_api_key.get_secret_value().strip()}"},
            files={
                "sdp": (None, offer, "application/sdp"),
                "session": (None, json.dumps(session_config(settings, instructions)), "application/json"),
            },
        )
    except httpx.TimeoutException as error:
        raise RealtimeError(504, "음성 서비스의 연결 시간이 초과되었습니다.") from error
    except httpx.RequestError as error:
        raise RealtimeError(502, "음성 서비스에 연결할 수 없습니다.") from error

    if upstream.is_success and upstream.text.startswith("v=0"):
        location = upstream.headers.get("location", "")
        match = re.fullmatch(r"/v1/realtime/calls/([A-Za-z0-9_-]{1,128})/?", urlsplit(location).path)
        return RealtimeCall(upstream.text, match[1] if match else None)

    logger.warning(
        "OpenAI Realtime call failed: status=%s request_id=%s",
        upstream.status_code,
        upstream.headers.get("x-request-id", "-"),
    )
    if upstream.status_code in (401, 403):
        raise RealtimeError(502, "서버의 OpenAI API 키와 프로젝트 권한을 확인해 주세요.")
    if upstream.status_code == 429:
        raise RealtimeError(429, "OpenAI 요청 한도 또는 결제 설정을 확인해 주세요.")
    raise RealtimeError(502, "OpenAI 음성 세션을 만들 수 없습니다. 서버 연결 로그를 확인해 주세요.")
