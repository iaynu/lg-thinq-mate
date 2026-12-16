"""Azure AI Speech(ko-KR 신경망 음성) 엔진.

알고 있는 REST 모양(공식 문서를 이 세션에서 다시 열어 보지는 못했다. 아래 [확인 필요] 참고):
- POST https://<리전>.tts.speech.microsoft.com/cognitiveservices/v1
- 머리글 Ocp-Apim-Subscription-Key, Content-Type: application/ssml+xml, X-Microsoft-OutputFormat, User-Agent
- 본문은 SSML: <speak version="1.0" xml:lang="ko-KR"><voice name="ko-KR-InJoonNeural">글</voice></speak>
- 출력 형식은 mp3 계열(audio-24khz-96kbitrate-mono-mp3)로 해서 키트의 소리 종류 알아보기·듣기 화면과 맞춘다.
환경 변수: AZURE_SPEECH_KEY, AZURE_SPEECH_REGION(예 koreacentral).
[확인 필요] 응답을 chunked로 흘려 보내는지(첫 조각 시간이 진짜 스트리밍인지). 이 키트는 조각으로 읽어 first_kind=stream으로 적지만,
서버가 전체를 모아 보내면 실제로는 full_response와 같다. 처음 --run에서 first_median_s와 total_median_s 차이로 판단한다.
[확인 필요] 리전 이름, 출력 형식 이름, 음성 이름(ko-KR-SunHiNeural, ko-KR-InJoonNeural)이 지금도 유효한지, SSML 발음 사전(<lexicon>·<phoneme>) 쓰는 법.
"""
import os
from typing import Dict, Tuple
from xml.sax.saxutils import escape, quoteattr

import common

ENGINE = "azure"
LANGUAGE = "ko-KR"
VOICES = ["ko-KR-InJoonNeural", "ko-KR-SunHiNeural"]  # 앞이 기본값
OUTPUT_FORMAT = "audio-24khz-96kbitrate-mono-mp3"
FIRST_KIND = "stream"  # 조각으로 읽는다. 진짜 스트리밍인지는 [확인 필요]
DEFAULT_REGION = "koreacentral"  # 가짜 모드 전용. 실제 호출은 AZURE_SPEECH_REGION이 있어야 한다


def region() -> str:
    return os.environ.get("AZURE_SPEECH_REGION", "").strip() or DEFAULT_REGION


def ssml(text: str, voice: str) -> str:
    return ('<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="%s">'
            "<voice name=%s>%s</voice></speak>" % (LANGUAGE, quoteattr(voice), escape(text)))


def build_request(text: str, voice: str, key: str, region_name: str = "") -> Tuple[str, Dict[str, str], bytes]:
    url = "https://%s.tts.speech.microsoft.com/cognitiveservices/v1" % (region_name or region())
    headers = {"Ocp-Apim-Subscription-Key": key, "Content-Type": "application/ssml+xml",
               "X-Microsoft-OutputFormat": OUTPUT_FORMAT, "User-Agent": "tts-test-kit"}
    return url, headers, ssml(text, voice).encode("utf-8")


def synth(transport, text: str, voice: str, key: str) -> Tuple[float, float, bytes]:
    url, headers, body = build_request(text, voice, key)
    return common.timed_post(transport, url, headers, body)
