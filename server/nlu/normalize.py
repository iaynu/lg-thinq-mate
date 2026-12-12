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
