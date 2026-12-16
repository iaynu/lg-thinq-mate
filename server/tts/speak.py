"""발음 표기 변환: 엔진에 보내기 직전에 읽히는 글만 바꾼다(예: GS25 → 지에스 이십오, 14:30 → 오후 두 시 삼십 분).

- 시각 낱말은 app/times.label(되읽기 "도착은 오후 3시까지")과 같다: 00:00 자정, 12:00 정오, 00:MM 밤 열두 시,
  12:MM 낮 열두 시. "오후 3시 30분"처럼 label이 만든 글도 같은 읽기(오후 세 시 삼십 분)로 바꾼다.

- 원문 text는 그대로 둔다. 이 변환은 엔진 어댑터가 본문을 만들 때만 쓰고, 캐시 키(speech_id)·로그·저장에는 원문을 쓴다.
- 규칙 글자는 tts/speak_rules.json에 있다(고치기 쉽게 코드 밖에 둔다). 시각 읽기는 코드 규칙이다.
- [확인 필요] 모든 읽기 방식은 청취 테스트로 검증한다.
"""

import functools
import hashlib
import json
import re
from pathlib import Path
from typing import List, Tuple

RULES_PATH = Path(__file__).resolve().parent / "speak_rules.json"

_NATIVE_HOURS = ["", "한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열", "열한", "열두"]
_SINO_TENS = ["", "십", "이십", "삼십", "사십", "오십"]
_SINO_ONES = ["", "일", "이", "삼", "사", "오", "육", "칠", "팔", "구"]
_TIME = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])")
# app/times.label이 만든 말: "오후 3시", "낮 12시 30분". 시간 길이("3시간")는 건드리지 않는다.
_LABEL = re.compile(r"(오전|오후|밤|낮) (1[0-2]|[1-9])시(?!간)(?: ([1-5]?\d)분)?")
# 읽기 코드(시각 규칙)를 바꾸면 올린다. 미리 만든 소리의 조건(rules_digest)에 들어가 옛 파일을 올리지 않게 한다.
READING_VERSION = 2


def hour_reading(hour24: int) -> str:
    """0~23시를 '때 + 고유어 시'로. 때 낱말은 times.label과 같다: 0시는 밤 열두 시, 12시는 낮 열두 시."""
    if hour24 == 0:
        period = "밤"
    elif hour24 == 12:
        period = "낮"
    else:
        period = "오전" if hour24 < 12 else "오후"
    hour12 = hour24 % 12 or 12
    return "%s %s 시" % (period, _NATIVE_HOURS[hour12])


def minute_reading(minute: int) -> str:
    """0~59분을 한자어 수로. 0분은 말하지 않는다(빈 글)."""
    if minute == 0:
        return ""
    return _SINO_TENS[minute // 10] + _SINO_ONES[minute % 10] + " 분"


def time_reading(match: "re.Match") -> str:
    hour, minute = int(match.group(1)), int(match.group(2))
    if minute == 0 and hour in (0, 12):
        return "자정" if hour == 0 else "정오"  # times.label과 같은 낱말
    return (hour_reading(hour) + " " + minute_reading(minute)).strip()


def label_reading(match: "re.Match") -> str:
    """times.label 모양("오후 3시 30분")을 읽기 글로. 때 낱말은 그대로 두고 숫자만 읽는다."""
    period, hour = match.group(1), int(match.group(2))
    minute = int(match.group(3)) if match.group(3) else 0
    return ("%s %s 시 %s" % (period, _NATIVE_HOURS[hour], minute_reading(minute))).strip()


@functools.lru_cache(maxsize=1)
def _rules() -> Tuple[Tuple[re.Pattern, str], ...]:
    data = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    pairs: List[Tuple[str, str]] = []
    for item in data.get("exact", []):
        source, target = item.get("from"), item.get("to")
        if not isinstance(source, str) or not source or not isinstance(target, str):
            raise ValueError("발음 규칙 항목이 잘못됐다(from·to 글이 필요하다)")
        pairs.append((source, target))
    # 긴 이름부터 맞춰야 GS25가 GS보다 먼저 잡힌다.
    pairs.sort(key=lambda pair: len(pair[0]), reverse=True)
    return tuple(
        (re.compile(r"(?<![A-Za-z0-9])" + re.escape(source) + r"(?![A-Za-z0-9])"), target)
        for source, target in pairs
    )


@functools.lru_cache(maxsize=1)
def rules_digest() -> str:
    """발음 규칙의 지문(규칙 항목 + 읽기 코드 버전). 미리 만든 소리의 조건에 넣는다(설명 글만 고치면 바뀌지 않는다)."""
    data = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    canonical = json.dumps({"exact": data.get("exact", []), "reading": READING_VERSION},
                           ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def to_speech_text(text: str) -> str:
    """엔진에 보낼 읽기 글. 시각을 먼저 읽고, 영문·숫자 이름을 규칙대로 바꾼다."""
    spoken = _TIME.sub(time_reading, text)
    spoken = _LABEL.sub(label_reading, spoken)
    for pattern, target in _rules():
        spoken = pattern.sub(target, spoken)
    return spoken
