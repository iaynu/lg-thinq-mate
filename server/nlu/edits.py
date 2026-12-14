"""코스 초안 고치기 말(서버 ⑦) → edit_plan. 닫힌 문구만 맞는다(정규화한 발화 전체가 목록과 같을 때).

- "방문 순서 바꿔줘" → reorder, "가는 길에 한 곳 들르자" → add_stop(경유 후보의 첫 곳).
- "들렀다 가자"(근처 찜한 곳 들르기)는 서버 ⑧ 몫이라 넣지 않는다. 방문지 빼기는 이번 범위 밖이다.
- 결과는 다시 승인이 필요한 새 초안일 뿐이다(확정은 승인 게이트).
"""

from typing import Optional

from nlu.normalize import variants, normalize

_REORDER = ("방문 순서 바꿔줘", "방문 순서 바꿔 주세요", "방문 순서를 바꿔줘", "방문 순서를 바꿔 주세요", "방문 순서 바꾸자",
            "순서 바꿔줘", "순서 바꿔 주세요", "순서를 바꿔줘", "순서를 바꿔 주세요", "순서 바꾸자", "순서를 바꾸자",
            "가는 순서 바꿔줘", "가는 순서를 바꿔줘")
_ADD_STOP = ("가는 길에 한 곳 들르자", "가는 길에 한곳 들르자", "가는 길에 한 군데 들르자", "가는 길에 한 곳 들를래",
             "가는 길에 한 군데 들를래", "가는 길에 한 곳 더 들르자", "가는 길에 한 곳 들러 줘", "가는 길에 한 곳 들러줘")
EDIT_PHRASES = {**{normalize(p): "reorder" for p in _REORDER}, **{normalize(p): "add_stop" for p in _ADD_STOP}}


def edit_op(text: str) -> Optional[str]:
    """reorder·add_stop 또는 None(이 문구가 아니다)."""
    for norm in variants(text):
        if norm in EDIT_PHRASES:
            return EDIT_PHRASES[norm]
    return None
