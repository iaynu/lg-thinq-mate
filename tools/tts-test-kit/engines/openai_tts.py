"""OpenAI gpt-4o-mini-tts 엔진.

공식 문서(developers.openai.com/api/docs/guides/text-to-speech, 2026-12-15 확인)에서 읽은 호출 모양:
- POST https://api.openai.com/v1/audio/speech, 머리글 Authorization: Bearer <키>, Content-Type: application/json
- 본문: model, input(4096자 이하), voice, instructions(말투 지시, 선택), response_format(mp3 기본), speed(0.25~4), stream_format
- 기본 응답은 오디오 조각을 chunk transfer encoding으로 흘려보낸다(첫 소리 시간을 첫 조각으로 잰다).
- 내장 음성 13개: alloy ash ballad coral echo fable onyx nova sage shimmer verse marin cedar (문서는 marin·cedar를 권한다)
[확인 필요] 한국어에 어울리는 음성은 문서에 없다(들어 보고 정한다). 한국어 억양 평가는 직접 듣고 판단한다.
[확인 필요] 문서가 gpt-4o-mini-tts를 2027-01-06에 종료한다고 적었다(실시간 API의 새 모델로 옮기라고 함). 시연(12월)에는
쓸 수 있지만 장기 선택 전에 확인해야 한다.
"""
import json
from typing import Dict, Tuple

import common

ENGINE = "openai"
URL = "https://api.openai.com/v1/audio/speech"
MODEL = "gpt-4o-mini-tts"
VOICES = ["marin", "cedar"]
FIRST_KIND = "stream"  # 첫 조각이 오면 소리가 시작되는 방식
INSTRUCTIONS = "차분하고 또렷한 한국어 조수석 안내 말투로, 너무 빠르지 않게 읽어 주세요. 장소 이름은 앞뒤를 살짝 띄어 읽어 주세요."


def build_request(text: str, voice: str, key: str, instructions: str = INSTRUCTIONS) -> Tuple[str, Dict[str, str], bytes]:
    body = {"model": MODEL, "input": text, "voice": voice, "response_format": "mp3"}
    if instructions:
        body["instructions"] = instructions
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    return URL, headers, json.dumps(body, ensure_ascii=False).encode("utf-8")


def synth(transport, text: str, voice: str, key: str, instructions: str = INSTRUCTIONS) -> Tuple[float, float, bytes]:
    """(첫 조각까지 초, 끝까지 초, 소리 바이트). instructions를 안 주면 기본 지시문(변형을 안 쓸 때의 기존 동작), 빈 값이면 지시문을 보내지 않는다."""
    url, headers, body = build_request(text, voice, key, instructions)
    return common.timed_post(transport, url, headers, body)
