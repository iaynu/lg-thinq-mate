"""M2 규칙 계층: 닫힌 목록과 발화 전체가 일치할 때만 규칙으로 처리한다."""

import asyncio
import json
import os
from pathlib import Path

import pytest

import schemas as s
from nlu import TEMPLATE_IDS, render, understand
from nlu.normalize import normalize
from nlu.understand import understand_rules
from scripts.golden_context import golden_ctx  # 평가 스크립트와 같이 쓰는 문맥 변환기(tests에서도 이 이름으로 쓴다)

APPROVE_Q = s.PendingQuestion(question_id="q", kind="approve_proposal", proposal_id="pr-1")
MORE_Q = s.PendingQuestion(question_id="q", kind="more_candidates")
OTHER_Q = s.PendingQuestion(question_id="q", kind="memory_scope")


def ctx(pending=None, candidates=0):
    return s.UnderstandContext(
        session_id="s1", pending_question=pending, candidate_ids=["c%d" % i for i in range(candidates)]
    )


def run(text, context=None):
    return asyncio.run(understand(text, context or ctx()))


def test_normalize_ignores_punctuation_and_spacing():
    assert normalize("  응,  그렇게 해! ") == normalize("응 그렇게 해") == "응그렇게해"
    assert normalize("여행 모드…켜줘?") == "여행모드켜줘"


# --- 같은 문장 "응 그렇게 해"가 직전 질문에 따라 달라진다 ------------------------------

def test_same_sentence_three_cases():
    text = "응 그렇게 해"
    approve = run(text, ctx(APPROVE_Q))
    assert (approve.type, approve.slots, approve.source, approve.confidence) == (
        s.IntentType.APPROVE, {"proposal_id": "pr-1"}, "rule", 1.0)
    more = run(text, ctx(MORE_Q))
    assert (more.type, more.slots, more.source) == (s.IntentType.MORE_DETAILS, {"what": "rest"}, "rule")
    none = run(text, ctx())
    assert none.type == s.IntentType.UNKNOWN and none.needs_clarification
    assert none.clarify_question_id == "clarify.no_question"


@pytest.mark.parametrize("text,expected", [
    ("응", s.IntentType.APPROVE), ("네", s.IntentType.APPROVE), ("좋아", s.IntentType.APPROVE),
    ("그걸로 해", s.IntentType.APPROVE), ("아니", s.IntentType.REJECT), ("됐어", s.IntentType.REJECT),
    ("나중에", s.IntentType.HOLD),
])
def test_short_answers_on_approve_question(text, expected):
    assert run(text, ctx(APPROVE_Q)).type == expected


def test_answers_without_proposal_id_have_no_slot():
    pq = s.PendingQuestion(question_id="q", kind="approve_proposal")
    assert run("응", ctx(pq)).slots == {}


@pytest.mark.parametrize("pending", [MORE_Q, OTHER_Q])
def test_no_or_hold_on_other_questions_asks_again(pending):
    for text in ("아니", "나중에"):
        intent = run(text, ctx(pending))
        assert intent.type == s.IntentType.UNKNOWN and intent.needs_clarification and intent.source == "rule"


def test_other_question_kind_never_approves():
    assert run("응", ctx(OTHER_Q)).type == s.IntentType.UNKNOWN


# --- 남는 말이 있으면 규칙이 아니다 --------------------------------------------------

@pytest.mark.parametrize("text", [
    "응 그렇게 해 그리고 카페도 넣어줘",
    "아니 카페 말고 전시로",
    "여행 모드 켜줘 그리고 추천해줘",
    "추천 그만이야 정말로",
    "2번이랑 3번",
    "두 번째 거 말고 세 번째",
    "나중에 생각해 보고 알려줄게 근데 날씨는 어때",
    "",
    "   ",
    "?!",
])
def test_leftover_words_are_not_rules(text):
    for context in (ctx(APPROVE_Q, 3), ctx(None, 3)):
        assert understand_rules(text, context) is None
        intent = run(text, context)
        assert intent.type == s.IntentType.UNKNOWN
        assert intent.source == "fallback" and intent.confidence == 0.0 and intent.needs_clarification


def test_no_partial_match():
    for text in ("여행", "모드", "추천", "그렇게", "첫 번째 두 번째"):
        assert understand_rules(text, ctx(APPROVE_Q, 3)) is None


# --- 번호 선택 ---------------------------------------------------------------------

@pytest.mark.parametrize("text,ranks", [
    ("2번", [2]), ("두 번째 거로 해줘", [2]), ("세 번째 곳 골라", [3]), ("첫 번째가 좋아", [1]),
    ("두 번째로 코스 짜줘", [2]), ("2번!", [2]),
])
def test_select_candidate(text, ranks):
    intent = run(text, ctx(None, 3))
    assert (intent.type, intent.slots, intent.source) == (s.IntentType.SELECT_CANDIDATE, {"ranks": ranks}, "rule")


def test_select_needs_candidates_in_range():
    none = run("2번", ctx(None, 0))
    assert none.type == s.IntentType.UNKNOWN and none.clarify_question_id == "clarify.no_candidates"
    out = run("5번", ctx(None, 3))
    assert out.type == s.IntentType.UNKNOWN and out.clarify_question_id == "clarify.rank_out_of_range"


# --- 제어 --------------------------------------------------------------------------

@pytest.mark.parametrize("text,type_,slots", [
    ("여행 모드", s.IntentType.START_TRAVEL, {}),
    ("추천 그만", s.IntentType.STOP_SUGGESTIONS, {}),
    ("아까 코스로", s.IntentType.REVERT, {"which": "previous"}),
    ("처음 짠 코스로 바꿔", s.IntentType.REVERT, {"which": "first"}),
    ("나머지도 들려줘", s.IntentType.MORE_DETAILS, {"what": "rest"}),
    ("더 자세히 말해줘", s.IntentType.MORE_DETAILS, {"what": "detail"}),
    ("여행 끝내줘", s.IntentType.END_TRIP, {}),
])
def test_controls_ignore_pending_question(text, type_, slots):
    for context in (ctx(), ctx(APPROVE_Q, 2)):
        intent = run(text, context)
        assert (intent.type, intent.slots, intent.source, intent.confidence) == (type_, slots, "rule", 1.0)


# --- 골든셋 ------------------------------------------------------------------------

RULE_TYPES = {
    "start_travel", "stop_suggestions", "revert", "more_details", "end_trip", "set_mode",
    "approve", "reject", "hold", "select_candidate", "answer", "ui_action",
}


def golden():
    path = os.environ.get("GOLDEN_PATH") or str(
        Path(__file__).resolve().parents[2] / "fixtures" / "utterances" / "golden_v0.json")
    if not Path(path).is_file():
        pytest.skip("골든셋 없음: " + path)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def rule_result(item):
    return understand_rules(item["text"], golden_ctx(item))


def test_golden_rule_matches_agree_with_expected_type():
    """규칙이 맞춘 발화는 항목의 문맥에서 모두 기대 의도와 같다(못 알아들어 None인 것은 허용). 슬롯은 의도만 비교한다."""
    wrong = []
    for item in golden():
        intent = rule_result(item)
        accepted = {item["expected"]["type"]} | {a["type"] for a in item["expected"].get("also") or []}
        if intent is not None and intent.type.value not in accepted:
            wrong.append((item["id"], item["text"], item["expected"]["type"], intent.type.value))
    assert [(i, got) for i, _text, _exp, got in wrong] == KNOWN_RULE_MISMATCHES


# 규칙이 틀린 의도를 낸 골든셋 항목(항목 id, 규칙이 낸 의도). 숨기지 않고 보고 대상으로 남긴다. 서버를 고치면 줄어든다.
# 기대 의도 또는 대안 정답(expected.also)과 같으면 맞다(docs/iaynu/llm-eval-errors.md).
# 전에 있던 U-119·U-139(other 질문의 "아니요"·"응": 규칙은 clarify.unsupported_answer로 되묻는다)는 되묻기를 대안 정답으로,
# U-274·275(동행 질문의 "혼자 가요"·"가족이랑 같이")는 기대값을 보기 값 answer(solo·family)로 고쳤다(app/prep.answer와 같은 길).
# (전에 있던 U-038·U-041~047·U-049~053은 골든셋 문맥(승인 질문·열린 변경안 1개, 후보 5개)을 채운 뒤 규칙이
#  기대 의도(select_candidate·approve·reject·hold)를 그대로 낸다. 아래 테스트가 확인한다.)
KNOWN_RULE_MISMATCHES = []

# 골든셋 문맥을 채워 규칙이 기대 의도와 같게 처리하게 된 항목. 예외 목록으로 되돌아가지 않게 따로 본다.
CONTEXT_FIXED = {"U-038": "select_candidate", **{"U-%03d" % n: "approve" for n in (41, 42, 43)},
                 **{"U-%03d" % n: "reject" for n in (44, 45, 46, 47)},
                 **{"U-%03d" % n: "hold" for n in (49, 50, 51, 52, 53)}}


def test_golden_context_fixed_items_match_by_rule():
    """문맥을 채운 13개는 규칙이 처리하고(None이 아님) 기대 의도와 같다."""
    items = {item["id"]: item for item in golden()}
    got = {}
    for item_id, expected in CONTEXT_FIXED.items():
        assert items[item_id]["expected"]["type"] == expected, item_id
        intent = rule_result(items[item_id])
        got[item_id] = intent.type.value if intent is not None else None
    assert got == CONTEXT_FIXED

# 규칙이 처리하지 않는 규칙 의도의 말(항목 id: 이유). 이유가 바뀌면 이 표를 같이 고친다.
UNCOVERED_RULE_TEXT = {
    "U-239": "화면 동작(ui_action): 풀어 쓴 말('지금 어디야 지도에서 보여줘'). 닫힌 문구가 아니라 LLM 몫",
    "U-249": "화면 동작(ui_action): '공원 찾아봐'는 추천과 구분되지 않는다. 닫힌 문구가 아니라 LLM 몫",
    "U-297": "화면 동작(ui_action): 정정형 발화('잠깐, 아니 안내 계속해'). 닫힌 문구가 아니라 LLM 몫",
    "U-318": "화면 동작(ui_action): 풀어 쓴 말('길 안내 일단 멈춰봐'). 닫힌 문구가 아니라 LLM 몫",
    "U-319": "화면 동작(ui_action): 풀어 쓴 말('장소 목록 다 펼쳐줘'). 닫힌 문구가 아니라 LLM 몫",
    "U-037": "정정형 발화(남는 말이 있다): 닫힌 목록 대상이 아니라 LLM 몫",
    "U-115": "answer의 자유 값('카페요'): other 질문의 값은 LLM이 뽑는다",
    "U-116": "answer의 자유 값('주차는 상관없어요'): LLM 몫",
    "U-118": "answer의 자유 값('둘 다요'): LLM 몫",
    "U-177": "승인 변형: 닫힌 목록에 없다(서버 쪽 문구 추가 후보). 승인 질문이 걸린 닫힌 말 ('진행해')",
    "U-179": "승인 변형: 닫힌 목록에 없다(서버 쪽 문구 추가 후보) ('응 해줘')",
    "U-182": "거절 변형: 닫힌 목록에 없다(서버 쪽 문구 추가 후보) ('그건 아니야')",
    "U-220": "띄어쓰기 없는 번호 선택: '할게' 꼬리를 번호 규칙이 받지 않는다(서버 쪽 확인) ('두번째로할게')",
    "U-221": "띄어쓰기 없는 승인: '응 그걸로 해' 문구가 목록에 없다(서버 쪽 확인) ('응그걸로해')",
    "U-092": "완곡한 종료('오늘은 여기까지 하자', 2026-12-15 기대값 end_trip): 일부러 규칙에 두지 않는다. LLM이 읽고 종료 확인 질문으로 처리한다(되돌릴 수 없는 종료)",
    "U-095": "완곡한 종료('이제 집에 갈게', 주인 확정 라벨 end_trip): 일부러 규칙에 두지 않는다. LLM이 읽고 종료 확인 질문으로 처리한다(되돌릴 수 없는 종료)",
    "U-188": "완곡한 종료('슬슬 마무리하자'): 일부러 규칙에 두지 않는다. LLM이 읽고 종료 확인 질문으로 처리한다(되돌릴 수 없는 종료)",
    "U-189": "완곡한 종료('오늘은 이만하면 됐어'): 일부러 규칙에 두지 않는다. LLM이 읽고 종료 확인 질문으로 처리한다(되돌릴 수 없는 종료)",
    "U-190": "완곡한 종료('이 정도면 충분해'): 일부러 규칙에 두지 않는다. LLM이 읽고 종료 확인 질문으로 처리한다(되돌릴 수 없는 종료)",
    "U-191": "완곡한 종료('그만 가자'): 일부러 규칙에 두지 않는다. LLM이 읽고 종료 확인 질문으로 처리한다(되돌릴 수 없는 종료)",
    "U-192": "완곡한 종료('다 봤으니까 정리하자'): 일부러 규칙에 두지 않는다. LLM이 읽고 종료 확인 질문으로 처리한다(되돌릴 수 없는 종료)",
    "U-193": "완곡한 종료('오늘 일정은 여기까지만 할게'): 일부러 규칙에 두지 않는다. LLM이 읽고 종료 확인 질문으로 처리한다(되돌릴 수 없는 종료)",
    "U-194": "완곡한 종료('여기서 접자'): 일부러 규칙에 두지 않는다. LLM이 읽고 종료 확인 질문으로 처리한다(되돌릴 수 없는 종료)",
    "U-195": "완곡한 종료('이제 끝내도 될 것 같아'): 일부러 규칙에 두지 않는다. LLM이 읽고 종료 확인 질문으로 처리한다(되돌릴 수 없는 종료)",
    # 골든 v2(U-239~U-303)에서 새로 규칙 몫으로 분류됐지만 규칙이 처리하지 않는 말: 모두 LLM 몫(또는 서버 쪽 문구 추가 후보)
    "U-264": "승인 변형: 닫힌 목록에 없다(서버 쪽 문구 추가 후보) ('그걸로 출발하자')",
    "U-284": "승인 변형: 닫힌 목록에 없다(서버 쪽 문구 추가 후보) ('그걸로 가자')",
    "U-285": "승인 변형: 닫힌 목록에 없다(서버 쪽 문구 추가 후보) ('좋아 그걸로')",
    "U-286": "승인 변형: 닫힌 목록에 없다(서버 쪽 문구 추가 후보) ('그 코스로 가줘')",
    "U-293": "승인 변형: 닫힌 목록에 없다(서버 쪽 문구 추가 후보) ('그걸로 좋아')",
    "U-269": "새 모드(content) 전환 말 + 여행 중 맥락: 규칙의 모드 표에 없다. LLM 몫",
    "U-270": "모드 전환의 다른 말투('홈으로 가줘'): 규칙의 모드 표에 없다. LLM 몫",
    "U-271": "모드 전환의 다른 말투('일상으로 바꿔줘'): 규칙의 모드 표에 없다. LLM 몫",
    "U-289": "후보 이름으로 고르기('카페로 할게'): LLM은 이름만 내고 번호 풀이는 서버가 한다(candidate_names는 골든 전용 문맥)",
    "U-290": "후보 이름으로 고르기('전시관으로 골라줘'): LLM 몫",
    "U-291": "후보 이름으로 고르기('공원으로 고를게'): LLM 몫",
    "U-292": "후보 이름으로 고르기, 부정 섞임('양평역 쪽 공원 말고 카페로'): LLM 몫",
    # 골든 수정판(U-304~): 새로 규칙 몫으로 분류됐지만 규칙이 처리하지 않는 말(LLM 몫 또는 서버 문구 추가 후보)
    "U-306": "근처 장소 제안(nearby) 승인 질문에서 '거기도 들렀다 가자': 승인으로 읽는 것은 LLM 몫(변경안 종류에 따라 뜻이 다르다)",
    "U-307": "근처 장소 제안(nearby) 승인 질문에서 '저기도 잠깐 들렀다 가자': LLM 몫",
    "U-309": "모드 전환의 다른 말투('홈 모드 켜줘'): 규칙의 모드 표에 없다. LLM 몫",
    "U-311": "새 모드(content) 전환 말 + 여행 중 맥락('지금 여행 중이지만 콘텐츠 모드 켜줘'): LLM 몫",
    "U-312": "승인 변형: 닫힌 목록에 없다(서버 쪽 문구 추가 후보) ('그걸로 확정할게')",
    "U-314": "후보 이름으로 고르기('공원 쪽으로 정할게'): LLM은 이름만, 번호 풀이는 서버",
    "U-315": "새 모드(thinq) 전환 말('씽큐로 전환해줘'): 규칙의 모드 표에 없다. LLM 몫",
    # 준비 질문 분위기·동행의 풀어 쓴 답(기대값을 보기 값 answer로 고친 항목): 닫힌 목록(nlu/prep_answers)에 없어 LLM이 보기 순번으로 고른다
    "U-276": "동행 질문의 풀어 쓴 답('친구 둘이서'): 닫힌 목록에 없다. LLM이 보기(friends)를 고른다",
    # U-277~280("부모님이랑 가요", "휴식 위주로요", "맛집 투어로", "문화 산책이 좋아")은 규칙 놓침 2단계(2026-12-21)의
    # 닫힌 앞말·끝말 떼기(nlu/prep_answers.py)로 규칙이 골든 기대값 그대로 처리한다.
}


def test_golden_short_utterances_covered():
    """규칙 의도의 말은 항목의 문맥에서 규칙으로 처리된다. 예외는 UNCOVERED_RULE_TEXT에만 이유와 함께 둔다."""
    uncovered = [
        item["id"] for item in golden()
        if item["expected"]["type"] in RULE_TYPES and rule_result(item) is None
    ]
    assert uncovered == sorted(UNCOVERED_RULE_TEXT)


def test_golden_non_rule_types_are_not_rule_matched():
    """규칙 의도가 아닌 것(LLM 몫)은 규칙이 처리하지 않는다. 규칙이 "그 질문엔 그 답을 받지 않아요"(unknown 되묻기)로
    끝내는 것은 처리가 아니다(기대 의도가 unknown인 항목과 어긋나지 않는다). 다른 의도를 내면 안 된다.
    예외: TIME_RULE_IDS(시각 질문이 걸렸고 발화 전체가 시각인 set_condition 항목)는 시각 규칙이 처리하는 것이 맞다.
    그 값은 아래 test_golden_time_answers_are_handled_by_rule_with_the_expected_key가 골든 기대값과 비교한다."""
    handled = [
        (item["id"], item["text"], rule_result(item).type.value) for item in golden()
        if item["expected"]["type"] not in RULE_TYPES and rule_result(item) is not None
        and rule_result(item).type.value != "unknown" and item["id"] not in TIME_RULE_IDS | FREE_TIME_IDS
    ]
    assert handled == KNOWN_NON_RULE_HANDLED


# ⑧ 주행: "다음 목적지로 …" 말은 규칙(nlu/drive.py)이 출발로 처리한다. 골든 라벨도 depart라 같다. 나머지 depart 말("출발해줘" 등)은 LLM 몫.
KNOWN_NON_RULE_HANDLED = [
    ("U-017", "주차 되는 데로 짜줘", "set_condition"), ("U-022", "주차 조건 빼줘", "set_condition"),  # rules-more(common_rules)
    ("U-088", "휴게소 들렀다 가자", "request_rest"),  # 휴게소 규칙(nlu/rules.py REST). 골든 라벨·장소 값과 같다
    ("U-263", "다음 목적지로 출발하자", "depart"), ("U-294", "이제 출발해", "depart"), ("U-295", "출발해줘", "depart"),
    # 상태 묻기 코스 답(app/status.py, nlu/rules.py STATUS_ITINERARY_PHRASES): 닫힌 말은 규칙이 처리하고 골든 라벨도 같다
    ("U-328", "얼마나 남았어", "ask_status"), ("U-329", "몇 시에 도착해", "ask_status"), ("U-330", "언제 도착해", "ask_status"),
    ("U-331", "다음은 어디야", "ask_status"), ("U-332", "귀가 몇 시야", "ask_status"), ("U-333", "집에 몇 시에 도착해", "ask_status"),
]

# 시각 질문(condition_value, arrive_by·return_by)이 걸렸고 발화 전체가 시각인 골든셋 항목: 규칙이 set_condition으로 처리한다.
# U-103("여섯 시까지", return_by)은 걸린 질문이 condition_value로 고쳐져 이제 규칙이 처리한다.
# U-164~171: 때 말(새벽·아침·낮·점심·저녁·밤) + 시각. 규칙의 시 범위 표와 골든 라벨이 같은지 값까지 비교한다.
DAYPART_IDS = {"U-%d" % n for n in range(164, 172)}
# U-229·U-281~283(v2): 시각 질문에 "오후 세 시"·"여섯 시까지요"·"밤 열 시까지요"·"오전 아홉 시까지요"로 답한 항목. 규칙이 값까지 기대와 같게 처리한다.
V2_TIME_IDS = {"U-229", "U-281", "U-282", "U-283"}
# U-230("네 시로 해줘", return_by): 규칙 놓침 2단계(2026-12-21)의 시각 답 끝말("로 해 줘") 떼기로 값까지 기대와 같게 처리한다.
V2_TIME_IDS |= {"U-230"}
# U-172~175: 때 말과 시가 어긋난 말(저녁 열두 시 등). 규칙은 처리하지 않는다(None 또는 되묻기).
DAYPART_MISMATCH_IDS = {"U-%d" % n for n in range(172, 176)}
TIME_RULE_IDS = {"U-103", "U-125", "U-126", "U-127"} | DAYPART_IDS | V2_TIME_IDS
FREE_TIME_IDS = {"U-%d" % n for n in range(147, 155)}  # "상관없어" 계열(unlimited)
FREE_TIME_IDS |= {"U-233"}  # "그냥 아무 때나"(arrive_by unlimited): 규칙 놓침 2단계(2026-12-21) TIME_FREE에 더했다


def test_golden_time_answers_are_handled_by_rule_with_the_expected_key():
    done = {}
    for item in golden():
        pq = item["context"]["pending_question"]
        if item["expected"]["type"] != "set_condition" or not pq or pq["kind"] != "condition_value":
            continue
        intent = rule_result(item)
        if intent is not None and item["id"] not in FREE_TIME_IDS and intent.type != s.IntentType.ANSWER:
            [cond] = intent.slots["conditions"]
            assert intent.type == s.IntentType.SET_CONDITION and cond["key"] == pq["condition_key"], item["id"]
            # 규칙이 낸 값(말한 그대로 "H:MM" + meridiem)이 골든 기대값과 같다
            assert [cond] == item["expected"]["slots"]["conditions"], item["id"]
            done[item["id"]] = cond
    assert set(done) == TIME_RULE_IDS
    assert done["U-103"] == {"key": "return_by", "value": "6:00", "meridiem": "none"}
    assert done["U-125"] == {"key": "arrive_by", "value": "3:00", "meridiem": "none"}
    assert done["U-126"] == {"key": "arrive_by", "value": "3:30", "meridiem": "none"}
    assert done["U-127"] == {"key": "arrive_by", "value": "9:00", "meridiem": "am"}


def test_golden_daypart_mismatches_are_not_handled_by_rule():
    """때 말과 시가 어긋난 말은 규칙이 set_condition으로 처리하지 않고, 기대(unknown + 되묻기)와 모순이 없다."""
    seen = set()
    for item in golden():
        if item["id"] not in DAYPART_MISMATCH_IDS:
            continue
        seen.add(item["id"])
        assert item["expected"]["type"] == "unknown" and item["expected"]["needs_clarification"] is True
        intent = rule_result(item)
        assert intent is None or (intent.type == s.IntentType.UNKNOWN and intent.needs_clarification), item["id"]
    assert seen == DAYPART_MISMATCH_IDS


# --- 시각·닫힌 말 규칙 ------------------------------------------------------------------

def pq(kind, **kw):
    return s.PendingQuestion(question_id="q", kind=kind, **kw)


def rule(text, pending=None):
    return understand_rules(text, ctx(pending))


@pytest.mark.parametrize("text,key,value,meridiem", [
    ("세 시까지", "arrive_by", "3:00", "none"), ("오후 세 시", "arrive_by", "3:00", "pm"),
    ("열다섯 시까지요", "return_by", "15:00", "pm"), ("오전 아홉 시 반", "return_by", "9:30", "am"),
    ("저녁 일곱 시쯤", "return_by", "7:00", "pm"),
])
def test_time_answer_to_condition_value_question(text, key, value, meridiem):
    intent = rule(text, pq("condition_value", condition_key=key))
    assert intent.type == s.IntentType.SET_CONDITION and intent.source == "rule" and intent.confidence == 1.0
    assert intent.slots == {"conditions": [{"key": key, "value": value, "meridiem": meridiem}]}
    s.validate_slots(intent)  # 슬롯 모양이 계약과 맞다


def test_time_rule_needs_a_time_question_and_a_whole_sentence_time():
    assert rule("세 시까지") is None  # 질문이 없다: 어느 시각인지 모른다
    assert rule("세 시까지", pq("other", condition_key="arrive_by")) is None
    assert rule("세 시까지", pq("condition_value", condition_key="place_type")) is None  # 시각 키가 아니다
    for text in ("양평에 세 시까지 도착하고 싶어", "네 시까지 가면 돼", "카페"):
        assert rule(text, pq("condition_value", condition_key="arrive_by")) is None


@pytest.mark.parametrize("text", [
    "돌봄 모드", "돌봄 모드로 바꿔줘", "돌봄 모드 켜줘", "돌봄 모드 해줘", "돌봄 모드로 전환해", "돌봄 모드 시작해",
    "케어 모드 해줘", "케어 모드로 전환해",
])
def test_care_mode_synonyms(text):
    intent = rule(text)
    assert (intent.type, intent.slots, intent.source) == (s.IntentType.SET_MODE, {"mode": "care"}, "rule")


@pytest.mark.parametrize("text", ["일상 모드로 돌아가줘", "일상 모드로 전환해"])
def test_daily_mode_synonyms(text):
    assert rule(text).slots == {"mode": "daily"}


@pytest.mark.parametrize("text,value", [
    ("맞아", "yes"), ("맞아요", "yes"), ("응", "yes"), ("그래", "yes"), ("그 장소야", "yes"),
    ("아니야", "no"), ("아니요", "no"), ("아냐", "no"), ("틀려", "no"),
])
def test_place_confirm_answers_are_answer_not_approve(text, value):
    intent = rule(text, pq("place_confirm", options=["yes", "no"]))
    assert (intent.type, intent.slots) == (s.IntentType.ANSWER, {"value": value})


@pytest.mark.parametrize("text,value", [
    ("1점", "1"), ("한 점", "1"), ("두 점", "2"), ("3점", "3"), ("네 점", "4"), ("다섯 점", "5"), ("5점", "5"),
    ("건너뛰어", "skip"), ("넘어가", "skip"), ("패스", "skip"), ("스킵", "skip"), ("그냥 넘어가", "skip"),
])
def test_rating_answers(text, value):
    intent = rule(text, pq("rating", options=["1", "2", "3", "4", "5", "skip"]))
    assert (intent.type, intent.slots) == (s.IntentType.ANSWER, {"value": value})


@pytest.mark.parametrize("text", ["맞아", "아니야", "4점", "건너뛰어", "패스"])
def test_typed_answers_do_nothing_without_their_question(text):
    assert rule(text) is None or rule(text).type == s.IntentType.UNKNOWN
    assert rule(text, pq("memory_scope")) is None or rule(text, pq("memory_scope")).type == s.IntentType.UNKNOWN
    assert rule("4점", pq("place_confirm")) is None
    assert rule("맞아", pq("rating")) is None or rule("맞아", pq("rating")).type == s.IntentType.UNKNOWN


FREE_TIME_PHRASES = [
    "상관없어", "상관없어요", "아무 때나", "아무때나", "아무 때나 괜찮아", "시간은 괜찮아", "시간 제한 없어",
    "시간 안 정해", "정해진 시간 없어", "언제든", "언제든 괜찮아", "따로 없어", "시간은 상관없어요",
]


@pytest.mark.parametrize("key", ["arrive_by", "return_by"])
@pytest.mark.parametrize("text", FREE_TIME_PHRASES)
def test_time_question_dont_care_is_unlimited(text, key):
    intent = rule(text, pq("condition_value", condition_key=key))
    assert intent.type == s.IntentType.SET_CONDITION and intent.source == "rule" and intent.confidence == 1.0
    assert intent.slots == {"conditions": [{"key": key, "unlimited": True}]}
    slot = s.validate_slots(intent).conditions[0]
    assert (slot.key, slot.unlimited, slot.value, slot.meridiem) == (key, True, None, None)


@pytest.mark.parametrize("pending", [
    None, pq("other", condition_key="arrive_by"), pq("destination_choice"), pq("condition_value", condition_key="parking"),
    pq("approve_proposal", proposal_id="pr-1"), pq("memory_scope"),
])
@pytest.mark.parametrize("text", FREE_TIME_PHRASES)
def test_dont_care_needs_the_time_question(text, pending):
    intent = rule(text, pending)
    assert intent is None or intent.type != s.IntentType.SET_CONDITION


@pytest.mark.parametrize("text", [
    "상관없어 세 시도 괜찮아", "상관없어 근데 세 시면 좋긴 해", "시간은 상관없는데 여섯 시쯤이면 좋겠어", "상관없어 추천해줘",
    "주차는 상관없어요", "아무 때나 좋아 응",
])
def test_dont_care_is_whole_sentence_only(text):
    assert rule(text, pq("condition_value", condition_key="arrive_by")) is None


def test_dont_care_does_not_change_approval_or_mode_rules():
    q = pq("condition_value", condition_key="arrive_by")
    assert rule("응", q).type == s.IntentType.UNKNOWN  # 시각 질문에 승인은 없다
    assert rule("케어 모드", q).slots == {"mode": "care"}
    assert rule("여행 끝내줘", q).type == s.IntentType.END_TRIP


def test_very_long_utterance_skips_all_rules():
    assert rule("응 " * 100, pq("approve_proposal", proposal_id="pr-1")) is None
    assert rule("여행 모드" + " " * 200) is None
    assert rule("여행 모드") is not None


def test_golden_time_free_answers_are_rules_and_no_false_positives():
    hits = {}
    for item in golden():
        intent = rule_result(item)
        pending = item["context"]["pending_question"]
        if intent is not None and intent.type == s.IntentType.SET_CONDITION and any(
                c.get("unlimited") and set(c) == {"key", "unlimited"} for c in intent.slots["conditions"]):
            hits[item["id"]] = intent
            assert item["expected"]["type"] == "set_condition" and pending["kind"] == "condition_value", item["id"]
            assert intent.slots["conditions"] == item["expected"]["slots"]["conditions"], item["id"]
    assert set(hits) == FREE_TIME_IDS


def ampm_question(key="arrive_by", values=("03:00", "15:00")):
    return pq("condition_value", condition_key=key,
              choices=[s.QuestionChoice(value=v, label=v) for v in values])


@pytest.mark.parametrize("text,value", [
    ("오전", "03:00"), ("오전요", "03:00"), ("오전이요", "03:00"), ("오전으로", "03:00"), ("오전으로 해줘", "03:00"),
    ("오전으로 할게", "03:00"), ("오전 할게", "03:00"), ("아침", "03:00"), ("새벽이요", "03:00"), ("새벽으로 해줘", "03:00"),
    ("오후", "15:00"), ("오후요", "15:00"), ("오후이요", "15:00"), ("오후로", "15:00"), ("오후로 해줘", "15:00"),
    ("오후로 해", "15:00"), ("오후로 할게", "15:00"), ("낮", "15:00"), ("저녁요", "15:00"), ("밤으로 해줘", "15:00"),
    ("오후!", "15:00"),
])
def test_meridiem_one_word_answer_picks_a_choice(text, value):
    for key in ("arrive_by", "return_by"):
        intent = rule(text, ampm_question(key))
        assert (intent.type, intent.slots, intent.source, intent.confidence) == (
            s.IntentType.ANSWER, {"value": value}, "rule", 1.0), key
        s.validate_slots(intent)


def test_meridiem_answer_takes_values_only_from_the_choices():
    q = ampm_question(values=("09:30", "21:30"))
    assert rule("오전", q).slots == {"value": "09:30"} and rule("오후", q).slots == {"value": "21:30"}
    q = ampm_question(values=("21:30", "09:30"))  # 보기 순서와 무관
    assert rule("오전", q).slots == {"value": "09:30"}


@pytest.mark.parametrize("text,value", [
    ("정오", "12:00"), ("낮", "12:00"), ("낮이요", "12:00"), ("자정", "00:00"), ("밤", "00:00"), ("밤으로 해줘", "00:00"),
])
def test_meridiem_answer_for_noon_or_midnight_question(text, value):
    assert rule(text, ampm_question(values=("12:00", "00:00"))).slots == {"value": value}
    assert rule(text, ampm_question(values=("00:00", "12:00"))).slots == {"value": value}


def test_meridiem_answer_needs_choices_and_a_time_question():
    for pending in (None, ampm_question(values=()), pq("condition_value", condition_key="arrive_by"),
                    pq("other", condition_key="arrive_by", choices=ampm_question().choices),
                    pq("approve_proposal", proposal_id="pr-1"), pq("destination_choice", choices=ampm_question().choices),
                    pq("condition_value", condition_key="parking", choices=ampm_question().choices)):
        intent = rule("오후", pending)
        assert intent is None or intent.type != s.IntentType.ANSWER


def test_meridiem_answer_is_not_given_when_choices_are_ambiguous_or_not_times():
    assert rule("오후", ampm_question(values=("03:00", "05:00"))) is None  # 둘 다 오전
    assert rule("오전", ampm_question(values=("13:00", "15:00"))) is None  # 둘 다 오후
    assert rule("오후", ampm_question(values=("yes", "no"))) is None
    assert rule("오후", ampm_question(values=("15:00",))) is None
    assert rule("오전", ampm_question(values=("12:00", "00:00"))) is not None  # 12시 질문의 오전=자정
    assert rule("정오", ampm_question(values=("03:00", "15:00"))).type == s.IntentType.SET_CONDITION  # 보기에 없다: 시각 규칙


@pytest.mark.parametrize("text", ["뒤에 거", "늦은 쪽", "오후 세 시 말고 오전", "오후 말고 오전", "오후에 가자", "오후 추천해줘"])
def test_meridiem_answer_whole_sentence_only(text):
    assert rule(text, ampm_question()) is None


def test_meridiem_rule_does_not_break_time_and_free_rules():
    q = ampm_question()
    assert rule("오후 세 시", q).type == s.IntentType.SET_CONDITION
    assert rule("세 시까지", q).slots["conditions"][0]["value"] == "3:00"
    assert rule("상관없어", q).slots == {"conditions": [{"key": "arrive_by", "unlimited": True}]}


# --- 응답 템플릿 -------------------------------------------------------------------

def test_render_returns_nonempty_str_for_all_templates():
    for template_id in TEMPLATE_IDS:
        text = render(template_id, {"rank": 2, "first": "A", "second": "B", "name": "C",
                                    "readback": "도착은 오후 3시까지", "theme": "D", "home": "오후 3시",
                                    "saved": "E", "via": "F", "home_via": "오후 4시",
                                    "place": "G", "eta": "오후 5시", "direct": "오후 5시", "drive": "10", "stay": "20",
                                    "wait": "5", "limit": "오후 4시", "arrive": "오후 3시"})
        assert isinstance(text, str) and text and "{" not in text


def test_render_covers_pipeline_templates():
    from app.pipeline import TEMPLATE_IDS as PIPELINE_IDS

    assert set(PIPELINE_IDS) <= set(TEMPLATE_IDS)


def test_render_inserts_given_values_only():
    assert render("ack.selected", {"rank": 3}) == "3번으로 할게요."
    with pytest.raises(ValueError):
        render("ack.selected", {})
    with pytest.raises(KeyError):
        render("nope", {})


def test_every_unknown_clarify_id_has_a_template():
    for text, context in (("응", ctx()), ("2번", ctx()), ("5번", ctx(None, 1)), ("아니", ctx(MORE_Q))):
        assert run(text, context).clarify_question_id in TEMPLATE_IDS
    assert run("몰라 뭐라는지").clarify_question_id in TEMPLATE_IDS


# --- 파이프라인 주입(app/*을 바꾸지 않는다) ------------------------------------------------

def test_nlu_injected_into_pipeline_ends_with_normal_sentence():
    """직전 질문이 approve_proposal일 때 "응 그렇게 해"는 규칙으로 approve가 되고, 화면이 본 변경안과 같으면
    승인 게이트를 지난다. render가 str을 돌려주므로 render_invalid 폴백 없이 정상 문장으로 끝난다."""
    import nlu
    from app.pipeline import Pipeline, Plan
    from gate_helpers import fresh_core, plan

    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    question = APPROVE_Q.model_copy(update={"proposal_id": proposal.id})

    def make_turn(turn_id, text):
        body = s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                            text=text, barge_in=False, observed=s.Observed(proposal_id=proposal.id))
        core.create_turn(body)

    # 1턴: 승인 질문을 한다(질문은 파이프라인이 Plan.pending_question으로 붙인다)
    ask = Plan("ask.approve_proposal", pending_question=question)
    make_turn("a", "여행 모드")
    asyncio.run(Pipeline(core, m2=lambda: nlu, route=lambda intent, ctx: ask).run("a"))
    first = core.bus.history("s")[-1].data
    assert first.state == "speaking" and first.reply.text == "이대로 확정할까요?"
    assert first.reply.pending_question.proposal_id == proposal.id

    # 2턴: 같은 문장이 그 질문에 묶여 approve가 되고 승인된다
    make_turn("b", "응 그렇게 해")
    asyncio.run(Pipeline(core, m2=lambda: nlu).run("b"))
    last = core.bus.history("s")[-1].data
    assert last.state == "speaking"
    assert last.reply.template_id == "ack.approved" and last.reply.text == "알겠어요, 그렇게 진행할게요."
    assert core.store.get_proposal(proposal.id).status == "approved"
    [_, metric] = [e for e in core.metrics.all() if e.type == "turn_completed"]
    assert metric.payload["intent_type"] == "approve"
    assert metric.payload["understand_source"] == "rule"
    assert metric.payload["outcome"] == "spoken"  # fallback(render_invalid 등)이 아니다


@pytest.mark.parametrize("text,mode", [
    ("일상 모드로 바꿔줘", "daily"), ("일상 모드", "daily"), ("케어 모드", "care"), ("케어 모드로 바꿔줘", "care"),
    ("여행 모드 꺼줘", "daily"),
])
def test_set_mode_rules(text, mode):
    intent = run(text)
    assert intent.type == s.IntentType.SET_MODE and intent.slots == {"mode": mode}
    assert intent.source == "rule" and intent.confidence == 1.0


def test_travel_mode_off_is_not_end_trip_and_end_trip_phrases_are_unchanged():
    assert run("여행 모드 꺼줘").type != s.IntentType.END_TRIP
    assert run("여행 끝내줘").type == s.IntentType.END_TRIP
    assert run("여행 모드로").type == s.IntentType.START_TRAVEL


@pytest.mark.parametrize("text", ["이제 집에 갈게", "이제 집에 갈게요", "오늘은 여기까지 하자", "오늘은 여기까지 하자요"])
def test_ambiguous_leaving_phrases_are_not_end_trip_rules(text):
    """종료 확신이 낮은 말은 규칙으로 여행을 끝내지 않는다(되묻기로 간다)."""
    assert run(text).type != s.IntentType.END_TRIP


def test_mode_rules_need_the_whole_sentence():
    """전체 일치 규칙을 지킨다: 남는 말이 있으면 규칙이 아니다."""
    for text in ("케어 모드로 바꾸고 추천해줘", "일상 모드 말고 여행 모드 꺼줘 제발"):
        assert run(text).source != "rule"
