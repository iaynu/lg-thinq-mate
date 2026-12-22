"""코스 추천 구간 음성 점검표의 자료(docs/iaynu/course-voice-audit.md가 같은 표를 사람이 읽는 글로 적는다).

한 줄 = (기능, 말, 문맥, 기대). 기대: ("rule", 의도, 슬롯 일부) = 규칙이 바로 처리, "LLM" = 규칙이 아니라 LLM 자리로 간다(LLM이 꺼지면
"잘 못 알아들었어요" 길), "OPUS" = Opus가 진행 중인 코스 비교 음성 동등성 PR 몫이라 이 표에서는 건드리지 않고 지금 동작만 적는다.
문맥: list = 추천 목록(후보 5곳, course_pick 3곳), draft = 코스 초안 승인 질문이 걸림, draftq = 질문 없이 열린 초안, none = 아무것도 없음.
"""

import schemas as s

I = s.IntentType
APPROVE = s.PendingQuestion(question_id="ask.confirm_course", kind="approve_proposal", proposal_id="p1")
DRAFT = [s.ProposalSummary(id="p1", trigger="user", reason="r")]


def _ctx(**kw):
    return s.UnderstandContext(session_id="s", trip_id="t", mode="travel", **kw)


CONTEXTS = {
    "list": _ctx(candidate_ids=["a", "b", "c", "d", "e"], course_pick=["a", "b", "c"]),
    "draft": _ctx(pending_question=APPROVE, open_proposals=DRAFT),
    "draftq": _ctx(open_proposals=DRAFT),
    "none": _ctx(),
}


def rule(kind, **slots):
    return ("rule", kind, slots)


ALL4 = ("list", "draft", "draftq", "none")
CASES = [
    # --- 코스 후보 고르기(A·B·C, 취향 맞춤/여유롭게/다채롭게): Opus 진행 중("코스 씨로 하자·그렇게 해") -----------------
    ("코스 고르기(A·B·C)", "A 코스로 해줘", ("list",), "OPUS"),
    ("코스 고르기(A·B·C)", "여유롭게 가는 코스로 해줘", ("list",), "OPUS"),
    ("코스 고르기(A·B·C)", "취향 맞춤 코스로 해줘", ("list",), "OPUS"),
    ("코스 고르기(A·B·C)", "두 번째 코스 보여줘", ("list",), "OPUS"),
    # --- 코스 만들기 버튼([맞춤 코스 만들기]) --------------------------------------------------------------------
    ("코스 만들기", "코스 만들어 줘", ("list",), rule(I.SELECT_CANDIDATE)),
    ("코스 만들기", "코스 짜줘", ("list",), rule(I.SELECT_CANDIDATE)),
    ("코스 만들기", "맞춤 코스 만들어 줘", ("list",), rule(I.SELECT_CANDIDATE)),            # 이번 PR에서 추가
    ("코스 만들기", "맞춤 코스 만들어 주세요", ("list",), rule(I.SELECT_CANDIDATE)),        # 이번 PR에서 추가
    ("코스 만들기", "맞춤 코스 짜 줘", ("list",), rule(I.SELECT_CANDIDATE)),                # 이번 PR에서 추가
    ("코스 만들기", "이 장소들로 코스 짜줘", ("list",), "LLM"),                              # 장소를 가리키는 말: 후속
    ("코스 만들기", "추천 코스 보여줘", ("list",), "LLM"),                                   # 화면 이동인지 만들기인지 모호: 후속
    # --- 코스 확인(승인): 승인·출발 의도는 규칙을 늘리지 않는다 -----------------------------------------------------
    ("코스 확인·승인", "이 코스로 확정해", ("draft",), rule(I.APPROVE)),
    ("코스 확인·승인", "이대로 출발하자", ("draft",), rule(I.APPROVE)),
    ("코스 확인·승인", "코스 확인할게", ("draft",), "LLM"),                                   # [코스 확인] 버튼 말: 승인인지 보기인지 모호
    ("코스 확인·승인", "코스 확인해줘", ("draft",), "LLM"),
    ("코스 확인·승인", "이대로 출발하자", ("none",), "LLM"),                                  # 승인 질문 없이는 규칙이 아니다(의도적)
    # --- 방문지 넣기 ------------------------------------------------------------------------------------------
    ("방문지 넣기", "한 곳 더 넣어줘", ("list", "draft", "none"), rule(I.EDIT_PLAN, op="add_stop")),
    ("방문지 넣기", "경유지 추가해줘", ("list", "draft", "none"), rule(I.EDIT_PLAN, op="add_stop")),
    ("방문지 넣기", "카페 하나 더 넣어줘", ("draft", "draftq"), rule(I.EDIT_PLAN, op="add_stop", place="카페")),
    ("방문지 넣기", "황리단길도 넣어줘", ("draft", "draftq"), rule(I.EDIT_PLAN, op="add_stop", place="황리단길")),
    ("방문지 넣기", "카페 하나 더 넣어줘", ("list", "none"), "LLM"),                         # 열린 초안이 없으면 규칙이 아니다
    ("근처 후보 추가", "근처 후보 추가해줘", ("draft",), "LLM"),                              # 후속: 근처 제안 연산(서버 ⑧)과 겹침
    ("근처 후보 추가", "근처 찜한 곳 들르자", ("draft",), "LLM"),
    ("근처 후보 추가", "근처에 갈 만한 곳 있어", ("draft",), "LLM"),
    # --- 방문지 빼기 -----------------------------------------------------------------------------------------
    ("방문지 빼기", "대릉원 빼 줘", ("draft", "draftq"), rule(I.EDIT_PLAN, op="remove_stop", place="대릉원")),
    ("방문지 빼기", "두 번째 곳 지워 줘", ("draft", "draftq"), rule(I.EDIT_PLAN, op="remove_stop", rank=2)),
    ("방문지 빼기", "그 카페 지워", ("draft",), "LLM"),                                       # 가리키는 말은 규칙이 아니다(의도적)
    # --- 방문 순서 바꾸기 --------------------------------------------------------------------------------------
    ("순서 바꾸기", "순서 바꿔줘", ("list", "draft", "none"), rule(I.EDIT_PLAN, op="reorder")),
    ("순서 바꾸기", "방문 순서 바꿔줘", ("list", "draft", "none"), rule(I.EDIT_PLAN, op="reorder")),
    ("순서 바꾸기", "빠른 순서로 바꿔줘", ("list", "draft", "none"), rule(I.EDIT_PLAN, op="fastest")),
    ("순서 바꾸기", "순서 다시 짜줘", ("list", "draft", "none"), rule(I.EDIT_PLAN, op="reorder")),          # 이번 PR에서 추가
    ("순서 바꾸기", "방문 순서 다시 짜줘", ("list", "draft", "none"), rule(I.EDIT_PLAN, op="reorder")),     # 이번 PR에서 추가
    ("순서 바꾸기", "가까운 곳부터 가자", ("draft",), "LLM"),
    # --- 귀가 시간 바꾸기 ---------------------------------------------------------------------------------------
    ("귀가 시간", "귀가 시간 8시로 바꿔줘", ALL4, rule(I.SET_CONDITION)),
    ("귀가 시간", "8시까지 돌아올게", ALL4, rule(I.SET_CONDITION)),
    ("귀가 시간", "저녁 7시까지 돌아와야 해", ALL4, rule(I.SET_CONDITION)),
    ("귀가 시간", "귀가 시간 바꿔줘", ("draft",), "LLM"),                                     # 값이 없다: 되묻기 길(후속)
    ("귀가 시간", "좀 일찍 들어가고 싶어", ("draft",), "LLM"),                                # 분량이 모호: 후속
    ("귀가 시간", "9시까지 돌아와도 돼", ("draft",), "LLM"),                                  # 허락 말투: 후속
    # --- 다시 추천 ---------------------------------------------------------------------------------------------
    ("다시 추천", "다른 코스 보여줘", ("list", "none"), rule(I.RECOMMEND)),
    ("다시 추천", "다시 추천해줘", ("list", "none"), rule(I.RECOMMEND)),
    ("다시 추천", "다른 후보 보여줘", ("list", "none"), rule(I.RECOMMEND)),
    ("다시 추천", "다른 후보 보여줘", ("draft", "draftq"), "LLM"),                             # 초안이 열려 있으면 승인 게이트와 닿아 규칙이 아니다(의도적)
    ("다시 추천", "코스 다시 짜줘", ("list", "draft"), "LLM"),                                # 다시 짜기(초안 대체): 후속
    # --- 지도에서 보기 / 화면 이동(ui_action) ---------------------------------------------------------------------
    ("지도 열기", "지도 보여줘", ALL4, rule(I.UI_ACTION, action="show_map")),
    ("지도 열기", "코스 지도 보여줘", ALL4, rule(I.UI_ACTION, action="show_map")),         # 이번 PR에서 추가
    ("지도 열기", "코스 지도로 보여줘", ALL4, rule(I.UI_ACTION, action="show_map")),       # 이번 PR에서 추가
    ("지도 열기", "지도 띄워줘", ALL4, rule(I.UI_ACTION, action="show_map")),              # 이번 PR에서 추가
    ("지도 열기", "지도에서 보여줘", ("list",), "LLM"),                                      # 무엇을 보일지 모호: 후속
    ("탭 이동", "전체 장소 보여줘", ALL4, rule(I.UI_ACTION, action="show_all_places")),
    ("탭 이동", "맞춤 추천 보여줘", ALL4, rule(I.UI_ACTION, action="show_recommended")),   # 이번 PR에서 추가
    ("탭 이동", "영상 찜 보여줘", ("list",), "LLM"),                                         # [영상 찜] 탭용 화면 동작이 계약에 없다: 후속(계약 변경 필요)
    # --- 되돌리기 ---------------------------------------------------------------------------------------------
    ("되돌리기", "아까 코스로", ALL4, rule(I.REVERT, which="previous")),
    ("되돌리기", "처음 코스로 돌려줘", ALL4, rule(I.REVERT, which="first")),
    # --- 자세히 ----------------------------------------------------------------------------------------------
    ("자세히", "나머지도 알려줘", ALL4, rule(I.MORE_DETAILS, what="rest")),
    ("자세히", "첫 번째 장소 설명해줘", ("list",), "LLM"),
]
