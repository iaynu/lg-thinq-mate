"""발화 정규화. 문장부호와 공백을 걷어 내고 끝의 "요"를 뗀다. 부분 일치는 만들지 않는다."""

import re
import unicodedata
from typing import List

_PUNCT = re.compile(r"[^\w\s]|_")
_SPACE = re.compile(r"\s+")


def normalize(text: str) -> str:
    """NFC, 소문자, 문장부호 제거, 공백 제거. 목록의 문구도 같은 함수로 만들어 비교한다."""
    text = unicodedata.normalize("NFC", text).lower()
    text = _PUNCT.sub(" ", text)
    return _SPACE.sub("", text)


def variants(text: str) -> List[str]:
    """비교할 형태들: 정규화한 것과, 끝의 "요"를 뗀 것(해요체 → 해체)."""
    norm = normalize(text)
    out = [norm]
    if len(norm) > 1 and norm.endswith("요"):
        out.append(norm[:-1])
    return out


# --- 말 이해 ③: 표현 정규화 확장(더하기만 한다. 먼저 variants()로 못 맞출 때만 쓴다) -------------------------
_NATIVE_HOURS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10,
                 "열한": 11, "열두": 12}
_NATIVE_BY_NUM = {str(n): word for word, n in _NATIVE_HOURS.items()}
_HOUR_WORD = "|".join(sorted(_NATIVE_HOURS, key=len, reverse=True))
# "두 시", "오후 두시"의 두: 앞이 한글이 아니거나 오전·오후 같은 때 말 바로 뒤. "세시간"(길이)은 시각이 아니다.
_NATIVE_HOUR = re.compile(r"(?:(?<![가-힣])|(?<=오전|오후|저녁|아침|새벽))(%s)\s*시(?!간)" % _HOUR_WORD)
_ARABIC_HOUR = re.compile(r"(?<!\d)(1[0-2]|[1-9])\s*시(?!간)")

# 높임 끝맺음 → 해체. 끝(문장 끝)에서만 바꾼다. "가자"·"하자"는 뭉치지 않는다(골든 U-262·U-304 라벨이 갈린다).
_ENDINGS = (("해주세요", "해줘"), ("해주십시오", "해줘"), ("하세요", "해"), ("합니다", "해"), ("합시다", "하자"),
            ("주세요", "줘"))


def flex_variants(text: str) -> List[str]:
    """variants()에 없는 추가 형태들: 시각 숫자(한글 ↔ 아라비아, 1~12시), 높임 끝맺음(합니다·하세요·해주세요).
    이 형태로만 맞은 말은 승인·종료·출발 같은 되돌리기 어려운 의도가 될 수 없다(nlu/understand.py가 막는다)."""
    base = unicodedata.normalize("NFC", text)
    texts = [base]
    to_arabic = _NATIVE_HOUR.sub(lambda m: "%d시" % _NATIVE_HOURS[m.group(1)], base)
    to_native = _ARABIC_HOUR.sub(lambda m: _NATIVE_BY_NUM[m.group(1)] + "시", base)
    texts += [t for t in (to_arabic, to_native) if t != base]
    out: List[str] = []
    seen = set(variants(text))
    for t in texts:
        for form in variants(t):
            candidates = [form]
            for old, new in _ENDINGS:
                for source in (form, form[:-1] if form.endswith("요") else form):
                    if source.endswith(old):
                        candidates.append(source[: -len(old)] + new)
            for c in candidates:
                if c and c not in seen:
                    seen.add(c)
                    out.append(c)
    return out
