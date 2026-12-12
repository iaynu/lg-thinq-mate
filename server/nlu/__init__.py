"""M2 대화 이해 규칙 계층. 닫힌 목록과 발화 전체가 일치할 때만 규칙으로 처리한다.

공개 함수(stubs/m2.py와 같은 이름, 같은 인자):
  async understand(text, ctx) -> Intent   (파이프라인은 동기·비동기 모두 받는다)
  render(template_id, values) -> str      (TurnReply는 파이프라인이 조립한다)
"""

from nlu.templates import TEMPLATE_IDS, render
from nlu.understand import understand

__all__ = ["TEMPLATE_IDS", "render", "understand"]
