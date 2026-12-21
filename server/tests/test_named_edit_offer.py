"""명세 S10~S12: 카페 휴식안이 열린 채 이름 말한 더하기·빼기 말(2026-12-21 점검 보고 중간 위험 2).

이름 말한 더하기·빼기(nlu/understand.py)는 사용자 코스 초안(trigger user)이 열려 있을 때만 본다. 카페 휴식안(trigger rest)만
열려 있으면 "카페는 빼고 가자"가 고치기("고칠 코스 초안이 없어요")가 되지 않고, 카페 안과 승인 질문은 그대로다.
실제 API 호출·키·서버 기동 없음(TestClient, 명세 지역 파일).
"""

import pytest

from test_spec_flow import at_four, cafe_offer, confirmed_with_rain_reconfirm, http, proposal, say, session_question  # noqa: F401
from test_spec_profile import clean  # noqa: F401 (clean: autouse)

pytestmark = pytest.mark.pipeline


@pytest.mark.parametrize("text", ["카페는 빼고 가자", "카페도 넣어 줘"])
def test_named_edits_on_the_cafe_offer_are_not_draft_edits(http, text):  # noqa: F811
    demo, watch = confirmed_with_rain_reconfirm(http)
    at_four(demo, watch)
    p1 = cafe_offer(demo, watch)
    reply = say(demo, text, proposal_id=p1.id)
    assert reply.template_id != "revise.no_draft"
    asked = session_question(demo)
    assert (asked.kind, asked.proposal_id) == ("approve_proposal", p1.id)
    assert proposal(p1.id).status == "open"
    watch.same()
    assert say(demo, "응", proposal_id=p1.id).template_id == "ack.approved"  # 대본대로 이어진다
    watch.approved()
