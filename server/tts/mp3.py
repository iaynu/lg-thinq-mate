"""문장별 MP3 조각을 이어 붙여 소리 하나로 만든다(바이트 단위, 다시 인코딩하지 않는다).

- 실제 엔진(OpenAI gpt-4o-mini-tts, mp3) 조각은 MPEG-2 Layer III, 24kHz, 모노, 128kbps 고정이고 ID3가 없다. 프레임
  하나가 384바이트(72 × 128000 / 24000)다. 가짜 엔진은 MPEG-1 44.1kHz 417바이트 프레임이다. 어느 쪽이든 프레임 머리로
  길이를 계산해 프레임 경계에서만 자르고 잇는다.
- 조각 첫 프레임이 LAME/Xing 정보 프레임("Info"·"Xing", 소리 없음)이면, 둘 이상을 이을 때 **모든 조각에서** 뺀다.
  두 번째 조각부터는 당연히 빼야 하고(중간에 정보 프레임이 끼면 디코더가 길이·여백을 잘못 읽는다), 첫 조각의 것도
  뺀다: 그 프레임 수·끝 여백은 첫 조각만 가리켜서, 남겨 두면 ffmpeg 계열 디코더(Chrome 등)가 첫 조각 길이에서
  소리를 잘라낼 수 있다. 정보 프레임이 없으면 디코더는 CBR로 보고 파일 끝까지 읽는다.
- 첫 조각의 정보 프레임을 남기는 쪽(처음 설계: 두 번째 조각부터만 뺀다)으로 되돌리려면 KEEP_FIRST_INFO를 True로
  바꾼다(한 줄). scripts/tts_splice_demo.py는 두 방식을 모두 써서 들어 볼 수 있게 한다.
- 조각 하나면 손대지 않고 그대로 돌려준다.
- 조각들의 형식(MPEG 판·샘플레이트·채널)이 다르거나 프레임으로 읽히지 않으면 Mp3Error. 부르는 쪽은 소리 없음(404)으로 다룬다.
"""

from typing import List, Optional, Sequence, Tuple

# (MPEG 판 비트) → 샘플레이트 표. 판 비트: 3 = MPEG-1, 2 = MPEG-2, 0 = MPEG-2.5(1은 예약).
_SAMPLE_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
# Layer III 비트레이트(kbps): MPEG-1과 MPEG-2/2.5가 다르다.
_BITRATES_V1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_BITRATES_V2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)


# 둘 이상을 이을 때 첫 조각의 LAME 정보 프레임을 남기는가. False(기본): 모든 조각에서 뺀다. True: 두 번째부터만 뺀다.
KEEP_FIRST_INFO = False


class Mp3Error(ValueError):
    """프레임으로 읽을 수 없거나 형식이 맞지 않는 조각."""


Frame = Tuple[int, int]  # (시작 위치, 길이)
Format = Tuple[int, int, int]  # (판 비트, 샘플레이트, 채널 모드)


def _header(data: bytes, at: int) -> Tuple[int, Format, bool]:
    """at 위치의 Layer III 프레임 머리를 읽는다. (프레임 길이, 형식, CRC 있음)."""
    if at + 4 > len(data) or data[at] != 0xFF or (data[at + 1] & 0xE0) != 0xE0:
        raise Mp3Error("no_sync")
    b1, b2, b3 = data[at + 1], data[at + 2], data[at + 3]
    version = (b1 >> 3) & 0x03
    layer = (b1 >> 1) & 0x03
    if version == 1 or layer != 1:  # 예약 판이거나 Layer III가 아니다
        raise Mp3Error("not_layer3")
    bitrate_index, rate_index = (b2 >> 4) & 0x0F, (b2 >> 2) & 0x03
    if bitrate_index in (0, 15) or rate_index == 3:  # free format·잘못된 값은 받지 않는다
        raise Mp3Error("bad_header")
    rate = _SAMPLE_RATES[version][rate_index]
    kbps = (_BITRATES_V1 if version == 3 else _BITRATES_V2)[bitrate_index]
    padding = (b2 >> 1) & 0x01
    coefficient = 144 if version == 3 else 72  # Layer III: 프레임당 샘플 1152(MPEG-1) / 576(MPEG-2·2.5)
    length = coefficient * kbps * 1000 // rate + padding
    channel_mode = (b3 >> 6) & 0x03
    crc = not (b1 & 0x01)
    return length, (version, rate, channel_mode), crc


def _audio_span(data: bytes) -> Tuple[int, int]:
    """ID3v2 머리와 ID3v1 꼬리를 뺀 소리 구간 [시작, 끝)."""
    start, end = 0, len(data)
    if data[:3] == b"ID3" and len(data) >= 10:
        size = 0
        for byte in data[6:10]:  # synchsafe 정수
            size = (size << 7) | (byte & 0x7F)
        start = 10 + size + (10 if data[5] & 0x10 else 0)  # 꼬리말(footer) 표시가 있으면 10바이트 더
    if end - start >= 128 and data[end - 128:end - 125] == b"TAG":
        end -= 128
    return start, end


def frames(data: bytes) -> Tuple[List[Frame], Format]:
    """조각의 프레임 목록과 형식. 프레임 머리가 끊기거나 마지막 프레임이 잘렸거나 형식이 섞이면 Mp3Error."""
    start, end = _audio_span(data)
    found: List[Frame] = []
    fmt = None
    at = start
    while at < end:
        length, frame_format, _ = _header(data, at)
        if fmt is None:
            fmt = frame_format
        elif frame_format != fmt:
            raise Mp3Error("mixed_format")
        if at + length > end:
            raise Mp3Error("truncated")
        found.append((at, length))
        at += length
    if fmt is None:
        raise Mp3Error("empty")
    return found, fmt


def is_info_frame(data: bytes, frame: Frame) -> bool:
    """LAME/Xing 정보 프레임인가(머리 + 사이드 정보 뒤에 "Info" 또는 "Xing")."""
    at, length = frame
    _, (version, _, channel_mode), crc = _header(data, at)
    mono = channel_mode == 3
    if version == 3:
        side = 17 if mono else 32
    else:
        side = 9 if mono else 17
    tag_at = at + 4 + (2 if crc else 0) + side
    return tag_at + 4 <= at + length and data[tag_at:tag_at + 4] in (b"Info", b"Xing")


def join(parts: Sequence[bytes], keep_first_info: Optional[bool] = None) -> bytes:
    """조각들을 순서대로 이어 소리 하나로. 조각 하나면 그대로, 둘 이상이면 정보 프레임과 ID3를 빼고 프레임만 잇는다.
    keep_first_info: 첫 조각의 정보 프레임을 남길지(주지 않으면 KEEP_FIRST_INFO)."""
    keep_first = KEEP_FIRST_INFO if keep_first_info is None else keep_first_info
    if not parts:
        raise Mp3Error("empty")
    if len(parts) == 1:
        return bytes(parts[0])
    out = bytearray()
    first_format = None
    for number, part in enumerate(parts):
        found, fmt = frames(part)
        if first_format is None:
            first_format = fmt
        elif fmt != first_format:
            raise Mp3Error("format_differs")
        if is_info_frame(part, found[0]) and not (keep_first and number == 0):
            found = found[1:]
        if found:
            out += part[found[0][0]:found[-1][0] + found[-1][1]]  # 프레임은 빈틈 없이 이어져 있다
    if not out:
        raise Mp3Error("empty")
    return bytes(out)
