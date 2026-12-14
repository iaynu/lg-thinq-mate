"""Google Cloud Text-to-Speech, Chirp 3: HD(ko-KR) 엔진.

공식 문서(docs.cloud.google.com/text-to-speech/docs/chirp3-hd, 2026-12-15 확인)에서 읽은 것:
- 음성 이름 형식 <로캘>-Chirp3-HD-<이름>, 예 ko-KR-Chirp3-HD-Kore. 이름 30개 표(Kore, Charon, Puck, Leda, Aoede …).
- 요청 필드(파이썬 예에서): input.text, voice.language_code·voice.name, audio_config.audio_encoding(LINEAR16·MP3·OGG_OPUS …),
  audio_config.speaking_rate(0.25~4.0, 스트리밍은 0.25~2.0). 쉼 태그 [pause short]/[pause long]/[pause]는 input.markup에 쓴다.
  ko-KR 발음 사전(custom_pronunciations, IPA 또는 X-SAMPA)과 쉼 태그는 ko-KR이 제외 목록에 없다.
- 스트리밍은 StreamingSynthesize(양방향 스트리밍, 파이썬 클라이언트 예만 있음).
[확인 필요] REST 주소(texttospeech.googleapis.com/v1/text:synthesize)와 JSON 이름(camelCase)은 문서 페이지에 없어 알려진 REST 모양을
따랐다. 이 키트는 REST 한 번 호출이라 "첫 소리까지"를 "응답 전체가 올 때까지"로 잰다(스트리밍보다 느리게 나온다).
[확인 필요] 30개 이름 중 ko-KR에서 실제로 되는 것(문서가 로캘별 표를 주지 않음). 기본은 Kore·Charon, 안 되면 다른 이름을 --voices로.
[확인 필요] API 키(X-Goog-Api-Key 머리글)로 Chirp 3 HD를 부를 수 있는지. 안 되면 GOOGLE_ACCESS_TOKEN(gcloud auth print-access-token)을 쓴다.
[확인 필요] 서버 TTS에서 쓸 StreamingSynthesize의 첫 소리 시간은 이 키트로 재지 못한다(다음 지시).
"""
import base64
import json
import os
from typing import Dict, Tuple

import common

ENGINE = "google"
URL = "https://texttospeech.googleapis.com/v1/text:synthesize"
LANGUAGE = "ko-KR"
VOICES = ["Kore", "Charon"]
FIRST_KIND = "full_response"  # REST는 응답이 한 번에 온다


def voice_name(short: str) -> str:
    return short if short.startswith(LANGUAGE) else "%s-Chirp3-HD-%s" % (LANGUAGE, short)


def auth_headers(key: str) -> Dict[str, str]:
    """GOOGLE_ACCESS_TOKEN이 정해져 있으면 Bearer, 아니면 API 키 머리글."""
    if os.environ.get("GOOGLE_ACCESS_TOKEN") == key:
        return {"Authorization": "Bearer " + key}
    return {"X-Goog-Api-Key": key}


def build_request(text: str, voice: str, key: str) -> Tuple[str, Dict[str, str], bytes]:
    body = {
        "input": {"text": text},
        "voice": {"languageCode": LANGUAGE, "name": voice_name(voice)},
        "audioConfig": {"audioEncoding": "MP3", "speakingRate": 1.0},
    }
    headers = {"Content-Type": "application/json; charset=utf-8"}
    headers.update(auth_headers(key))
    return URL, headers, json.dumps(body, ensure_ascii=False).encode("utf-8")


def synth(transport, text: str, voice: str, key: str) -> Tuple[float, float, bytes]:
    url, headers, body = build_request(text, voice, key)
    first, total, raw = common.timed_post(transport, url, headers, body)
    try:
        audio = base64.b64decode(json.loads(raw.decode("utf-8"))["audioContent"])
    except (ValueError, KeyError, TypeError):
        raise common.TransportError("응답에 audioContent가 없다") from None
    return first, total, audio
