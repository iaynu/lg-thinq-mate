"""WAV 머리 읽기. 약속한 녹음(PCM 16bit, 모노, 16kHz)만 받는다. 소리 내용은 보지 않는다."""

import struct
from typing import Optional

SAMPLE_RATE = 16000
BYTES_PER_SECOND = SAMPLE_RATE * 2  # 16bit 모노


class WavError(ValueError):
    """WAV가 아니거나 약속한 형식이 아니다(422). 메시지는 이유 코드뿐이다."""


def duration_ms(data: bytes) -> int:
    """녹음 길이(ms). RIFF/WAVE, fmt(PCM 1, 모노, 16000Hz, 16bit), data 조각이 있어야 한다.
    녹음 중에 쓰는 WAV는 data 길이를 0이나 최대값으로 둘 수 있어, 남은 바이트보다 크면 남은 만큼으로 센다."""
    if len(data) < 12 or data[0:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise WavError("not_wav")
    offset, fmt_ok, samples = 12, False, None  # type: int, bool, Optional[int]
    while offset + 8 <= len(data):
        chunk_id = data[offset:offset + 4]
        (size,) = struct.unpack_from("<I", data, offset + 4)
        body = offset + 8
        if chunk_id == b"fmt ":
            if size < 16 or body + 16 > len(data):
                raise WavError("bad_fmt")
            audio_format, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", data, body)
            if (audio_format, channels, rate, bits) != (1, 1, SAMPLE_RATE, 16):
                raise WavError("unsupported_format")
            fmt_ok = True
        elif chunk_id == b"data":
            if not fmt_ok:
                raise WavError("data_before_fmt")
            samples = min(size, len(data) - body)
            break
        offset = body + size + (size & 1)  # 조각은 짝수 바이트로 맞춘다
    if samples is None:
        raise WavError("no_data")
    return samples * 1000 // BYTES_PER_SECOND
