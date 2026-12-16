"""응답 문장을 소리 단위(문장 하나)로 자른다. 서버 TTS의 캐시 단위이고, 미리 만들 조합 목록(tts/pregen.py,
scripts/pregen_tts.py)도 이 함수로 잘라야 서버가 찾는 글과 파일 이름(pregen.file_name)이 맞는다.

규칙: 문장 끝 부호(. ? !, 여러 개 이어진 것 포함) 뒤에 공백이 오면 거기서 자른다. 부호는 앞 문장에 남기고, 조각의
앞뒤 공백은 지운다. 빈 조각은 버린다. 공백 없이 이어진 부호("6.5km", "가?!다")에서는 자르지 않는다.
예: "{readback}로 할게요. {name}, 목적지로 저장했어요." → ["…로 할게요.", "…, 목적지로 저장했어요."]
"""

import re
from typing import List

_BOUNDARY = re.compile(r"(?<=[.?!])\s+")


def split_sentences(text: str) -> List[str]:
    """글을 문장 단위 조각으로. 자를 곳이 없으면 [앞뒤 공백을 지운 글](빈 글이면 []). 조각을 공백 하나로 이으면
    원문의 공백만 바뀐 글이 된다(글자는 빠지거나 더해지지 않는다)."""
    return [piece for piece in (part.strip() for part in _BOUNDARY.split(text or "")) if piece]
