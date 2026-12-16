"""ElevenLabs Flash v2.5 엔진(한국어).

알고 있는 REST 모양(공식 문서를 이 세션에서 다시 열어 보지는 못했다. 아래 [확인 필요] 참고):
- POST https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream?output_format=mp3_44100_128
- 머리글 xi-api-key, Content-Type: application/json
- 본문 {"text": 글, "model_id": "eleven_flash_v2_5", "language_code": "ko"}
- 스트리밍 엔드포인트라 첫 조각 시간을 재고 first_kind=stream.
환경 변수: ELEVENLABS_API_KEY, 음성 ID는 ELEVENLABS_VOICE_IDS(쉼표) 또는 --voices "elevenlabs=<id>,<id>".
음성 ID는 **기본값을 두지 않는다**(한국어에 어울리는 ID를 확신할 수 없어 지어내지 않는다). 비어 있으면 안내만 하고 건너뛴다.
ElevenLabs 화면(Voices)에서 한국어로 들어 보고 ID를 복사해 넣는다.
[확인 필요] language_code 필드 지원 여부(안 되면 400이 난다. 그때는 이 필드를 뺀다), output_format 이름, 가격(크레딧 배율).
"""
import os
import urllib.parse
from typing import Dict, List, Tuple

import json

import common

ENGINE = "elevenlabs"
MODEL = "eleven_flash_v2_5"
BASE = "https://api.elevenlabs.io/v1/text-to-speech/"
OUTPUT_FORMAT = "mp3_44100_128"
VOICES: List[str] = []  # 기본 ID 없음: default_voices()가 환경 변수에서 읽는다
FIRST_KIND = "stream"
NO_VOICE_HELP = ("ElevenLabs 음성 ID가 없다. 환경 변수 ELEVENLABS_VOICE_IDS(쉼표)나 --voices \"elevenlabs=<id>,<id>\"로 넣으세요 "
                 "(ElevenLabs 화면에서 한국어로 들어 보고 ID를 복사). 그때까지 elevenlabs는 건너뜁니다.")


def default_voices() -> List[str]:
    return [v.strip() for v in os.environ.get("ELEVENLABS_VOICE_IDS", "").split(",") if v.strip()]


def build_request(text: str, voice: str, key: str) -> Tuple[str, Dict[str, str], bytes]:
    url = "%s%s/stream?output_format=%s" % (BASE, urllib.parse.quote(voice, safe=""), OUTPUT_FORMAT)
    body = {"text": text, "model_id": MODEL, "language_code": "ko"}
    headers = {"xi-api-key": key, "Content-Type": "application/json"}
    return url, headers, json.dumps(body, ensure_ascii=False).encode("utf-8")


def synth(transport, text: str, voice: str, key: str) -> Tuple[float, float, bytes]:
    url, headers, body = build_request(text, voice, key)
    return common.timed_post(transport, url, headers, body)
