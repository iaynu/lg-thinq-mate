"""TTS 청취 테스트 키트의 공용 부분: 대사 읽기, 키 가리기, 호출 통로(진짜·가짜), 비용 어림, 소리 종류 알아보기.

표준 라이브러리만 쓴다(설치 없음). 키는 환경 변수에서만 읽고, 어떤 출력·파일에도 싣지 않는다.
"""
import base64
import io
import json
import math
import os
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
LINES_PATH = HERE / "lines.json"
VARIANTS_PATH = HERE / "variants.json"
DEFAULT_OUT = HERE / "out"

# 키 이름(환경 변수). 값은 어디에도 싣지 않는다.
KEY_ENV = {
    "openai": ["OPENAI_API_KEY"],
    "google": ["GOOGLE_API_KEY", "GOOGLE_ACCESS_TOKEN"],  # 둘 중 하나: API 키 또는 gcloud 접근 토큰
    "azure": ["AZURE_SPEECH_KEY"],
    "elevenlabs": ["ELEVENLABS_API_KEY"],
}
# 키 말고도 있어야 하는 환경 변수(비밀이 아니다: 리전 이름). 없으면 그 엔진은 키가 없는 것으로 본다.
EXTRA_ENV = {
    "azure": ["AZURE_SPEECH_REGION"],
}
# 기본 엔진: 키가 없으면 건너뛴다. 아래 NEW_ENGINES는 키가 있을 때만 기본 목록에 자동으로 들어간다.
DEFAULT_ENGINES = ["google", "openai"]
NEW_ENGINES = ["azure", "elevenlabs"]


def load_lines(path: Optional[Path] = None) -> List[Dict]:
    data = json.loads(Path(path or LINES_PATH).read_text(encoding="utf-8"))
    lines = data["lines"] if isinstance(data, dict) else data
    seen = set()
    for line in lines:
        if not line.get("id") or not str(line.get("text", "")).strip():
            raise ValueError("대사에는 id와 text가 있어야 한다: %r" % (line.get("id"),))
        if line["id"] in seen:
            raise ValueError("대사 id가 겹친다: " + line["id"])
        seen.add(line["id"])
    return lines


def spoken(line: Dict) -> str:
    """실제로 읽힐 글: speak가 있으면 그것, 없으면 text."""
    return str(line.get("speak") or line["text"])


def text_for(line: Dict, variant: Optional[Dict] = None) -> str:
    """변형이 있으면 그 규칙으로 읽을 글: use_speak면 speak(없으면 text), 아니면 text 그대로. 변형이 없으면 spoken()."""
    if variant is None:
        return spoken(line)
    return spoken(line) if variant.get("use_speak") else str(line["text"])


def load_variants(path: Optional[Path] = None) -> List[Dict]:
    """variants.json의 변형 목록. 각 변형: id, label, instructions(빈 값이면 안 보냄), use_speak."""
    data = json.loads(Path(path or VARIANTS_PATH).read_text(encoding="utf-8"))
    items = data["variants"] if isinstance(data, dict) else data
    seen = set()
    out = []
    for item in items:
        if not item.get("id"):
            raise ValueError("변형에는 id가 있어야 한다: %r" % (item,))
        if item["id"] in seen:
            raise ValueError("변형 id가 겹친다: " + item["id"])
        seen.add(item["id"])
        out.append({"id": str(item["id"]), "label": str(item.get("label", "")),
                    "instructions": str(item.get("instructions") or ""), "use_speak": bool(item.get("use_speak"))})
    return out


# --- 키 ----------------------------------------------------------------------------------------------


def secrets_in_env() -> List[str]:
    """환경에 있는 키 값들(가릴 대상). 짧은 값은 오탐이 많아 8자 이상만."""
    out = []
    for names in KEY_ENV.values():
        for name in names:
            value = os.environ.get(name, "")
            if len(value) >= 8:
                out.append(value)
    return out


def redact(text: str, secrets: Optional[Iterable[str]] = None) -> str:
    """글 안의 키 값을 ***로 바꾼다. 출력·로그·파일에 쓸 글은 모두 이것을 거친다."""
    for secret in (secrets if secrets is not None else secrets_in_env()):
        if secret:
            text = text.replace(secret, "***")
    return text


def key_status() -> Dict[str, str]:
    """엔진마다 키가 있는지만(값은 말하지 않는다)."""
    status = {}
    for engine, names in KEY_ENV.items():
        have = [n for n in names if os.environ.get(n)]
        text = ("있음(%s)" % have[0]) if have else "없음(%s)" % " 또는 ".join(names)
        lacking = [n for n in EXTRA_ENV.get(engine, []) if not os.environ.get(n)]
        if lacking:
            text += (", " if have else " + ") + "없음(%s)" % " 또는 ".join(lacking)
        status[engine] = text
    return status


def engines_with_keys() -> List[str]:
    """키(와 리전 같은 필수 값)가 모두 설정된 엔진 이름들."""
    out = []
    for engine, names in KEY_ENV.items():
        if any(os.environ.get(n) for n in names) and all(os.environ.get(n) for n in EXTRA_ENV.get(engine, [])):
            out.append(engine)
    return out


# --- 호출 통로 ---------------------------------------------------------------------------------------


class TransportError(Exception):
    """호출 실패. 메시지에는 상태 코드와 (가린) 짧은 이유만 담는다."""


class UrlTransport:
    """진짜 HTTP. POST 본문을 보내고 응답 조각을 돌려준다(첫 조각이 오면 바로 읽을 수 있게 흘려보낸다)."""

    def __init__(self, timeout: float = 60.0, chunk: int = 4096):
        self.timeout, self.chunk = timeout, chunk

    def post(self, url: str, headers: Dict[str, str], body: bytes) -> Iterator[bytes]:
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            response = urllib.request.urlopen(request, timeout=self.timeout)
        except urllib.error.HTTPError as error:
            reason = ""
            try:
                reason = error.read(300).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                pass
            raise TransportError("HTTP %s %s" % (error.code, redact(reason).strip()[:200])) from None
        except urllib.error.URLError as error:
            raise TransportError("연결 실패: %s" % redact(str(error.reason))[:200]) from None
        except OSError as error:
            raise TransportError("연결 실패: %s" % redact(str(error))[:200]) from None
        with response:
            while True:
                piece = response.read(self.chunk)
                if not piece:
                    return
                yield piece


def fake_audio(text: str, seed: str = "") -> bytes:
    """가짜 소리(WAV 사인파). 글자 수에 비례해 길고, seed마다 높이가 다르다. 듣기 화면 연습용."""
    rate = 8000
    seconds = min(6.0, max(0.6, len(text) / 9.0))
    freq = 300 + (sum(ord(c) for c in seed) % 7) * 70
    frames = bytearray()
    for i in range(int(rate * seconds)):
        envelope = min(1.0, i / 400.0, (rate * seconds - i) / 400.0)
        frames += struct.pack("<h", int(6000 * envelope * math.sin(2 * math.pi * freq * i / rate)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return buf.getvalue()


def _fake_text_and_voice(url: str, body: bytes) -> Tuple[str, str]:
    """엔진이 보낸 본문에서 (글, 음성)을 읽는다: OpenAI·Google은 JSON, Azure는 SSML, ElevenLabs는 JSON(음성은 주소)."""
    raw = body.decode("utf-8")
    if raw.lstrip().startswith("<"):
        import xml.etree.ElementTree as ET
        root = ET.fromstring(raw)
        voice_el = next((e for e in root.iter() if e.tag.split("}")[-1] == "voice"), None)
        return ("".join(voice_el.itertext()) if voice_el is not None else ""), (voice_el.get("name", "") if voice_el is not None else "")
    payload = json.loads(raw)
    if "elevenlabs" in url:
        return str(payload.get("text", "")), urllib.parse.unquote(url.split("/text-to-speech/")[-1].split("/")[0])
    text = (payload.get("input") if isinstance(payload.get("input"), str) else (payload.get("input") or {}).get("text", ""))
    voice = payload.get("voice") if isinstance(payload.get("voice"), str) else (payload.get("voice") or {}).get("name", "")
    return text, voice


class FakeTransport:
    """가짜 응답(키·네트워크 없음). 엔진이 보낸 본문에서 글을 읽어 가짜 소리를 만든다.

    first_delay·rest_delay(초)는 지연 측정 연습용. 실패를 시험하려면 fail_on(글에 이 낱말이 있으면 실패)을 쓴다.
    """

    def __init__(self, first_delay: float = 0.0, rest_delay: float = 0.0, fail_on: Optional[str] = None):
        self.first_delay, self.rest_delay, self.fail_on = first_delay, rest_delay, fail_on
        self.calls: List[Tuple[str, Dict[str, str], bytes]] = []

    def post(self, url: str, headers: Dict[str, str], body: bytes) -> Iterator[bytes]:
        self.calls.append((url, dict(headers), body))
        text, voice = _fake_text_and_voice(url, body)
        if self.fail_on and self.fail_on in text:
            raise TransportError("HTTP 500 가짜 실패")
        audio = fake_audio(text, voice)
        if self.first_delay:
            time.sleep(self.first_delay)
        if "googleapis" in url:  # 한 번에 JSON으로(구글 REST는 스트리밍이 아니다)
            yield json.dumps({"audioContent": base64.b64encode(audio).decode("ascii")}).encode("utf-8")
            return
        step = max(1, len(audio) // 4)
        for start in range(0, len(audio), step):
            if self.rest_delay and start:
                time.sleep(self.rest_delay)
            yield audio[start:start + step]


# --- 소리 종류 ---------------------------------------------------------------------------------------


AUDIO_BY_EXT = {  # 맨 앞 바이트로 모를 때 파일 이름 끝으로 짐작
    ".wav": ("wav", "audio/wav"), ".mp3": ("mp3", "audio/mpeg"), ".ogg": ("ogg", "audio/ogg"), ".opus": ("ogg", "audio/ogg"),
    ".m4a": ("m4a", "audio/mp4"), ".mp4": ("m4a", "audio/mp4"), ".aac": ("aac", "audio/aac"), ".3gp": ("3gp", "audio/3gpp"),
    ".amr": ("amr", "audio/amr"), ".webm": ("webm", "audio/webm"),
}


def sniff_audio(data: bytes, name: str = "") -> Tuple[str, str]:
    """맨 앞 바이트로 (확장자, MIME)을 알아낸다. 모르면 name(파일 이름)의 끝으로 짐작한다."""
    if data[:4] == b"RIFF":
        return "wav", "audio/wav"
    if data[:4] == b"OggS":
        return "ogg", "audio/ogg"
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        by_name = AUDIO_BY_EXT.get(Path(name).suffix.lower()) if name else None
        return by_name if by_name and by_name[0] == "aac" else ("mp3", "audio/mpeg")
    if data[4:8] == b"ftyp":
        return "m4a", "audio/mp4"
    if data[:4] == bytes([0x1A, 0x45, 0xDF, 0xA3]):
        return "webm", "audio/webm"
    if data[:5] == b"#!AMR":
        return "amr", "audio/amr"
    return AUDIO_BY_EXT.get(Path(name).suffix.lower(), ("bin", "application/octet-stream")) if name else ("bin", "application/octet-stream")


def import_recordings(folder: Path, lines: List[Dict], out_dir: Path) -> Tuple[List[Dict], List[str]]:
    """폰으로 녹음한 파일(L01.m4a …)을 out/audio/로 복사해 청취 조각(engine=device_rec)으로 돌려준다.

    파일 이름의 앞부분(확장자 뺀 것)이 대사 id와 같아야 한다(대소문자 무시). 없는 대사는 건너뛰고 경고만 낸다.
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise ValueError("--import-audio 폴더가 없다: %s" % folder)
    found: Dict[str, List[Path]] = {}
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix.lower() in AUDIO_BY_EXT:
            found.setdefault(path.stem.upper(), []).append(path)
    audio_dir = out_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    clips: List[Dict] = []
    warnings: List[str] = []
    for line in lines:
        files = found.get(line["id"].upper())
        if not files:
            warnings.append("녹음 파일 없음: %s.*" % line["id"])
            continue
        if len(files) > 1:
            warnings.append("%s 파일이 여러 개라 첫 번째만 쓴다: %s" % (line["id"], ", ".join(f.name for f in files)))
        data = files[0].read_bytes()
        if not data:
            warnings.append("빈 파일: %s" % files[0].name)
            continue
        ext, _mime = sniff_audio(data, files[0].name)
        saved = "audio/%s_device_rec.%s" % (line["id"], ext if ext != "bin" else files[0].suffix.lower().lstrip("."))
        (out_dir / saved).write_bytes(data)
        clips.append({"line_id": line["id"], "text": line["text"], "engine": "device_rec", "voice": "폰 녹음", "file": saved})
    return clips, warnings


def configure_stdout() -> None:
    """출력이 파이프·파일로 갈 때는 UTF-8로 내보내고(cp949 같은 지역 코드면 한글이 깨진다), 어떤 경우에도 인코딩 오류로 멈추지 않게 한다.

    콘솔 창(tty)은 파이썬이 알아서 유니코드로 쓰므로 건드리지 않는다.
    """
    import sys
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            if stream.isatty():
                reconfigure(errors="replace")
            else:
                reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


# --- 비용 어림 ---------------------------------------------------------------------------------------

# 값은 주인이 준 비교 보고서(2026-12-09)를 옮긴 어림이다. 가격은 바뀐다: 실제 값은 각 콘솔에서 확인 [확인 필요]
PRICE = {
    "google_free_chars_per_month": 1_000_000,
    "google_usd_per_million_chars": 30.0,          # 무료량 넘은 뒤
    "openai_usd_per_million_text_tokens": 0.60,
    "openai_usd_per_audio_minute": 0.015,
    "azure_free_chars_per_month": 500_000,
    "azure_usd_per_million_chars": 15.0,            # 무료량 넘은 뒤 신경망 음성(어림, 확인 필요)
    "elevenlabs_credits_per_char": 0.5,             # Flash/Turbo 모델(어림, 확인 필요)
    "elevenlabs_usd_per_credit": 0.0002,            # 유료 요금제 크레딧 단가를 어림(확인 필요). 무료 요금제는 월 약 1만 크레딧
    "chars_per_text_token": 2.0,                    # 한국어 글자당 토큰(어림, 확인 필요)
    "spoken_chars_per_second": 5.0,                 # 말하는 속도(어림, 확인 필요)
}


def estimate_cost(engine: str, chars: int, calls: int) -> float:
    """호출 calls번, 총 chars자(호출마다 보낸 글자 합)의 예상 비용(달러, 어림)."""
    if engine == "google":
        return max(0.0, chars - PRICE["google_free_chars_per_month"]) / 1e6 * PRICE["google_usd_per_million_chars"]
    if engine == "openai":
        text = chars / PRICE["chars_per_text_token"] / 1e6 * PRICE["openai_usd_per_million_text_tokens"]
        minutes = chars / PRICE["spoken_chars_per_second"] / 60.0
        return text + minutes * PRICE["openai_usd_per_audio_minute"]
    if engine == "azure":
        return max(0.0, chars - PRICE["azure_free_chars_per_month"]) / 1e6 * PRICE["azure_usd_per_million_chars"]
    if engine == "elevenlabs":
        return elevenlabs_credits(chars) * PRICE["elevenlabs_usd_per_credit"]
    return 0.0


def elevenlabs_credits(chars: int) -> float:
    return chars * PRICE["elevenlabs_credits_per_char"]


# --- 시간 재기 ---------------------------------------------------------------------------------------


def timed_post(transport, url: str, headers: Dict[str, str], body: bytes) -> Tuple[float, float, bytes]:
    """보내고 (첫 조각까지 초, 끝까지 초, 받은 바이트)를 돌려준다. 첫 조각 = 비어 있지 않은 첫 응답 조각."""
    started = time.perf_counter()
    first: Optional[float] = None
    parts: List[bytes] = []
    for piece in transport.post(url, headers, body):
        if piece and first is None:
            first = time.perf_counter() - started
        parts.append(piece)
    total = time.perf_counter() - started
    if first is None:
        raise TransportError("빈 응답")
    return first, total, b"".join(parts)
