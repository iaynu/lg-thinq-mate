"""PR #91 보완(Fable 검토): 3질문 흐름의 말 답과 "코스 만들어 줘".

- 보기 글자(app/prep.py PREP_QUESTIONS의 label)와 화면 버튼 글자("연인과", "자연", "즉흥" 등)를 그대로 말하면 그 버튼
  (터치 턴 choice)과 같은 결과다: 같은 원장 값, 같은 다음 질문.
- 준비 질문이 걸린 채 다른 조건을 말하면 조건을 반영하고 같은 질문을 다시 잇는다.
- "코스 만들어 줘"도 observed.list_version이 있어야 한다. "이대로 코스 만들어 줘"는 닫힌 문구가 아니다.
"""

import pytest

from app import main, prep
from nlu import rules
from nlu.normalize import normalize
from test_ask_questions import press
from test_demo_scenario import demo_server, http  # noqa: F401  (autouse 시연 환경)
from test_destination_voice import stored, waiting
from test_mood import recommend, start
from test_mvp_flow import open_proposals
from test_prep_voice import at_companions, at_mood, at_return

pytestmark = pytest.mark.pipeline

AT = {"companions": at_companions, "mood": at_mood, "return_by": at_return}
# 화면(UI 새 버전) 버튼 글자 중 서버 보기 글자와 다른 것: BRIDGE.md 1.5.3 "분위기(mood) 값".
SCREEN_LABELS = [("companions", "연인과", "friends"), ("companions", "연인", "friends"),
                 ("companions", "친구·연인", "friends"), ("mood", "자연", "view"), ("mood", "즉흥", "skip"),
                 ("mood", "문화·산책", "culture")]
SPOKEN = ([(key, label, value) for key in prep.ORDER for value, label in prep.PREP_QUESTIONS[key][3]]
          + SCREEN_LABELS)


def outcome(demo, reply, key):
    """비교할 결과: 응답 문장 종류, 다음 질문 키, 원장의 그 키 값(출처·시각 제외)."""
    following = reply.pending_question.condition_key if reply.pending_question is not None else None
    kind = reply.template_id if not reply.template_id.startswith("rec.") else "rec"
    return kind, following, stored(demo)[1].get(key)


@pytest.mark.parametrize("key, label, value", SPOKEN, ids=["%s:%s" % (k, l) for k, l, _ in SPOKEN])
def test_saying_a_choice_label_does_what_its_button_does(http, key, label, value):
    """모든 보기 글자: 말로 하면 그 보기 버튼(터치 턴 choice)과 같은 결과다."""
    voice, screen = AT[key](http), AT[key](http)
    said = voice.say(label)
    pressed = press(screen, value, waiting(screen).question_id)
    assert outcome(voice, said, key) == outcome(screen, pressed, key)
    assert said.template_id != "clarify.unsupported"


def test_the_time_choice_label_is_a_closed_phrase():
    assert normalize("내일 아무 때나") in rules.TIME_FREE


# --- 질문 중 다른 조건 ------------------------------------------------------------------------------------


def test_another_condition_during_the_companions_question_asks_it_again(http):
    """"여행 모드" → 동행 질문 → "비 오면 실내로": 조건을 반영하고 같은 질문을 다시 잇는다."""
    voice = at_companions(http)
    first = waiting(voice).question_id
    version = voice.ledger()["version"]
    reply = voice.say("비 오면 실내로")
    assert reply.template_id == "cond.applied.ask_companions"
    assert reply.text == "조건을 반영했어요. 누구와 함께 가세요?"
    assert reply.pending_question.question_id == first and waiting(voice).question_id == first
    assert voice.ledger()["version"] == version + 1
    reply = voice.say("혼자")  # 흐름은 그대로 이어진다
    assert (reply.template_id, reply.pending_question.condition_key) == ("prep.set.ask_mood", "mood")


def test_another_condition_during_the_mood_question_asks_it_again(http):
    voice = at_mood(http)
    reply = voice.say("비 오면 실내로")
    assert reply.template_id == "cond.applied.ask_mood" and waiting(voice).condition_key == "mood"


def test_a_time_said_during_the_companions_question_reads_back_and_asks_again(http):
    """시각 되읽기 문장 뒤에도 같은 질문을 잇는다. 귀가 시각을 말했으면 나중에 귀가 시각은 묻지 않는다."""
    voice = at_companions(http)
    reply = voice.say("여섯 시까지 돌아와야 해")
    assert reply.template_id.startswith("cond.applied.time") and reply.template_id.endswith(".ask_companions")
    assert waiting(voice).condition_key == "companions"
    voice.say("혼자")
    reply = voice.say("맛집")
    assert reply.template_id.startswith("rec.") and waiting(voice) is None


# --- "코스 만들어 줘" ---------------------------------------------------------------------------------------


def test_spoken_course_without_list_version_makes_nothing(http):
    demo = start(http, mood="food")
    assert recommend(demo)["course_pick"]
    reply = demo.say("코스 만들어 줘")  # 화면이 list_version을 채우지 않았다
    assert reply.template_id == "clarify.reread_list"
    assert "화면의 목록을 다시 보고 번호를 말씀해 주세요" in reply.text
    assert open_proposals(demo) == []


def test_keep_this_course_is_not_a_course_pick_phrase():
    assert normalize("이대로 코스 만들어 줘") not in rules.COURSE_PICK
    assert normalize("바로 코스 만들어 줘") in rules.COURSE_PICK
