"""응답 문장 템플릿. 숫자·시각은 받은 값을 자리에 끼우기만 하고 여기서 만들지 않는다(통합 규칙 4)."""

from typing import Any, Dict

# template_id -> 문장. 자리는 {이름}. TurnReply(pending_question 포함)는 파이프라인이 조립한다.
_TEMPLATES: Dict[str, str] = {
    "ask.approve_proposal": "이대로 확정할까요?",
    "ask.more_candidates": "나머지 후보도 들려 드릴까요?",
    # 파이프라인이 쓰는 템플릿(app/pipeline.py TEMPLATE_IDS). stubs/m2.py와 같은 문장이다.
    "need_trip": "먼저 여행 모드를 시작해 주세요.",
    "rest.service_area_unavailable": "현재 경로에서 확인된 휴게소가 없어요. 안전한 곳에서 쉬어 가세요.",
    "not_ready": "아직 그 요청은 처리할 수 없어요.",
    "sorry.retry": "죄송해요, 그사이 상황이 바뀌어서 처리하지 못했어요. 다시 말씀해 주세요.",
    # 준비 질문(app/prep.py ORDER): 동행 → 분위기 → 귀가 시각. 목적지 우선 흐름은 목적지 → 도착 시각 → 동행 → 분위기.
    # 확정 시연 대본(docs/iaynu/script-align.md) 01: 시작 응답은 첫 질문만 말한다(여행 모드 화면이 시작을 보여 준다).
    "ack.start_travel": "누구와 함께 가세요?",
    "ack.start_travel.plain": "여행 모드를 시작할게요.",
    "dest.set.ask_arrive": "{name}, 목적지로 저장했어요. 몇 시까지 도착하면 될까요?",
    "dest.which": "{name} 중 어디로 갈까요? 장소 이름으로 말씀해 주세요.",
    "prep.no_destination": "알겠어요. 목적지 없이 둘러볼게요.",
    "prep.set": "좋아요, 반영했어요.",
    "prep.skip": "알겠어요, 건너뛸게요.",
    "ack.stop_suggestions": "추천을 멈출게요.",
    "ack.reverted": "이전 코스로 돌아갈게요.",
    "ack.more_details": "나머지도 알려 드릴게요.",
    "ack.end_trip": "여행을 마칠게요.",
    "ack.screen": "알겠어요.",  # ⑥ 화면 동작
    "error.screen_unavailable": "지금 화면에서는 할 수 없어요.",
    "ack.depart": "다음 목적지로 출발할게요.",  # ⑧ 주행
    "ack.mode_daily": "일상 모드로 바꿀게요.",
    "ack.mode_care": "케어 모드로 바꿀게요. 안의 기능은 아직 준비 중이에요.",
    "ack.mode_content": "콘텐츠 모드로 바꿀게요. 안의 기능은 아직 준비 중이에요.",  # 1.5. 문장은 서버 ⑤에서 다듬는다
    "ack.mode_thinq": "ThinQ Mate 모드로 바꿀게요. 안의 기능은 아직 준비 중이에요.",
    # 모드 확인 질문·종료 안전장치(서버 ②-B). 안내 문장에 종료 문구를 넣지 않는다. app/core.py ANNOUNCE_TEXT와 같은 문장.
    "ask.mode_switch": "진행 중인 여행은 그대로 둘까요?",
    "ack.trip_kept": "여행은 그대로 둘게요.",
    "ack.resume_travel": "하던 여행을 이어서 할게요.",
    "ack.resume_travel.pending": "하던 여행을 이어서 할게요. 확정을 기다리는 변경안이 하나 있어요.",
    "ack.resume_travel.pendings": "하던 여행을 이어서 할게요. 확정을 기다리는 변경안이 있어요.",
    "ack.mode_daily.ask": "일상 모드로 바꿀게요. 진행 중인 여행은 그대로 둘까요?",
    "ack.mode_daily.kept": "일상 모드로 바꿀게요. 여행은 그대로 둘게요.",
    "ack.mode_care.ask": "케어 모드로 바꿀게요. 진행 중인 여행은 그대로 둘까요?",
    "ack.mode_care.kept": "케어 모드로 바꿀게요. 여행은 그대로 둘게요.",
    "ack.mode_content.ask": "콘텐츠 모드로 바꿀게요. 진행 중인 여행은 그대로 둘까요?",
    "ack.mode_content.kept": "콘텐츠 모드로 바꿀게요. 여행은 그대로 둘게요.",
    "ack.mode_thinq.ask": "ThinQ Mate 모드로 바꿀게요. 진행 중인 여행은 그대로 둘까요?",
    "ack.mode_thinq.kept": "ThinQ Mate 모드로 바꿀게요. 여행은 그대로 둘게요.",
    "ask.end_again": "끝낼지 한 번 더 여쭤볼게요. 진행 중인 여행은 그대로 둘까요?",
    "clarify.question_gone": "그 질문은 이미 지나갔어요.",
    "error.travel_only": "그건 여행 모드에서 할 수 있어요. '여행 모드'라고 말해 주세요.",
    "ack.approved": "알겠어요, 그렇게 진행할게요.",
    # 대본 07: 첫 코스 초안(확정본 없음, trigger user)을 말로 승인했을 때. {first}는 첫 방문지의 부르는 이름.
    "ack.approved.course": "코스를 확정했어요. 첫 목적지인 {first:으로} 안내할게요.",
    "ack.rejected": "알겠어요, 그 안은 접어 둘게요.",
    "ack.held": "알겠어요, 결정은 나중에 해요.",
    "ack.selected": "{rank}번으로 할게요.",
    "clarify.unknown": "잘 못 알아들었어요. 다시 말씀해 주세요.",
    "clarify.no_question": "어떤 말씀에 대한 답인지 모르겠어요. 다시 말씀해 주세요.",
    "clarify.unsupported_answer": "그 질문에는 다른 말로 답해 주세요.",
    "clarify.no_candidates": "고를 후보가 아직 없어요. 먼저 추천을 받아 볼까요?",
    "clarify.rank_out_of_range": "그 번호의 후보는 없어요. 다시 말씀해 주세요.",
    "clarify.no_course_pick": "지금 조건에 맞는 곳이 없어서 코스를 만들지 않았어요. 조건을 바꾸거나 직접 골라 주세요.",
    "clarify.repeat": "다시 말씀해 주세요.",
    "ask.confirm_course": "이 코스로 확정할까요?",
    # 위반이 있는 안의 확정 질문(app/pipeline.py _confirm_template)
    "ask.confirm_course.rain": "비 예보가 있어요. 그래도 이 코스로 확정할까요?",
    "ask.confirm_course.hours": "영업 시간이 맞지 않는 곳이 있어요. 그래도 이 코스로 확정할까요?",
    "ask.confirm_course.return": "귀가 시각을 넘겨요. 그래도 이 코스로 확정할까요?",
    "ask.confirm_course.violation": "조건에 맞지 않는 점이 있어요. 그래도 이 코스로 확정할까요?",
    # 코스 초안 고치기(서버 ⑦, app/revise.py). 새 초안은 다시 확정을 묻는다. 위반이 있으면 위의 확정 질문을 쓴다.
    "revise.reordered": "방문 순서를 바꿨어요. 이 코스로 확정할까요?",
    "revise.added": "{name}에 들르는 코스로 바꿨어요. 이 코스로 확정할까요?",
    # 대본 06: 경유 후보의 첫 곳을 더했고(가는 길에 한 곳 들르자) 위반이 없을 때. {home}은 새 초안의 귀가 예정(app.times.label).
    "revise.added.first": "첫 번째 추천인 {name:을} 경유지로 추가했어요. 예상 귀가 시각은 {home:이에요}. 이 코스로 출발할까요?",
    "revise.removed": "{name:을} 뺀 코스로 바꿨어요. 이 코스로 확정할까요?",  # remove_stop(2026-12-21)
    "revise.remove_unknown": "코스에서 뺄 곳을 찾지 못했어요. 코스에 있는 장소 이름으로 다시 말씀해 주세요.",
    "revise.last_stop": "남은 방문지가 한 곳이라 뺄 수 없어요.",
    "revise.no_draft": "고칠 코스 초안이 없어요. 먼저 후보 번호로 코스를 만들어 주세요.",
    # 초안이 없을 때(코스 비교 화면 등, 확정본도 없음) 장소를 말한 빼기·추가(2026-12-22 평가 화면 건). 바꾸는 것은 없다
    "revise.no_draft.named": "먼저 코스를 확인해 주세요. 그다음에 빼거나 더할 수 있어요.",
    "revise.one_stop": "방문지가 한 곳이라 순서를 바꿀 수 없어요.",
    "revise.no_via": "가는 길에 들를 만한 곳을 찾지 못했어요.",
    "revise.failed": "코스를 고치지 못했어요. 잠시 뒤 다시 말씀해 주세요.",
    "error.ambiguous_target": "어느 변경안인지 알려 주세요.",
    "error.proposal_not_open": "그 변경안은 이미 처리됐어요.",
    "error.invalid_state": "지금은 그 요청을 할 수 없어요.",
    "ask.press_confirm": "화면에서 확정을 눌러 주세요.",
    "ask.after_question": "질문이 끝난 뒤에 말씀해 주세요.",
    "clarify.reread_list": "목록이 바뀌었을 수 있어요. 화면의 목록을 다시 보고 번호를 말씀해 주세요.",
    "clarify.name_not_in_list": "목록에서 찾지 못한 곳이 있어요. 화면의 목록을 다시 보고 이름이나 번호로 말씀해 주세요.",
    "clarify.name_ambiguous": "그 이름의 곳이 목록에 여럿 있어요. 번호로 말씀해 주세요.",
    "clarify.decision": "어떻게 할지 확실히 알아듣지 못했어요. 한 번 더 말씀해 주세요.",
    # 조건 변경·추천. {first}·{second}는 M4 후보의 값(지금은 place_id). 숫자는 넣지 않는다.
    "ack.already_set": "이미 그렇게 되어 있어요.",
    # 같은 귀가 시각을 다시 말했는데 지금 코스가 그 시각을 넘는다. {limit}는 원장 시각, {eta}는 M5 귀가 예정.
    "ack.already_set.late": "돌아오는 시각은 이미 {limit}까지로 되어 있어요. 그런데 지금 코스는 {eta}에 돌아와서 그 시각을 넘어요.",
    "rec.engine_failed": "추천을 가져오지 못했어요. 잠시 뒤 다시 요청해 주세요.",
    # 추천 응답은 질문 없는 문장만 쓴다(나머지 읽어 주기를 구현하면 "나머지도 들려 드릴까요?"를 더한다).
    # 두 장소를 두 문장으로(문장마다 값 하나라 미리 만든 소리를 쓸 수 있다: scripts/enumerate_pregen_texts.py)
    "rec.many.noq": "가장 잘 맞는 곳은 {first:이에요}. 그다음은 {second:이에요}.",
    # 위반이 있거나 확인하지 못한 후보는 "맞는 곳"이라고 말하지 않는다. 순서는 목록 그대로.
    "rec.top": "가장 잘 맞는 곳은 {first:이에요}.",
    "rec.violated": "{first}부터 보여 드려요. 다만 조건에 맞지 않는 점이 있어요.",
    "rec.unknown": "{first}부터 보여 드려요. 다만 확인이 필요한 조건이 있어요.",
    "rec.one": "조건에 맞는 곳은 {first} 한 곳이에요.",
    "rec.none": "조건에 맞는 곳을 찾지 못했어요. 조건을 바꿔서 다시 말씀해 주세요.",
    # 대본 04: 준비 질문의 마지막 답 뒤 둘러보기(주제 묶음) 추천은 맨 앞 주제 제목만 말한다({theme}은 엔진의 주제 제목 글자).
    "rec.theme": "{theme}",
    "cond.applied": "조건을 반영했어요.",
    "cond.kept_itinerary": "조건을 반영했어요. 확정한 코스는 그대로 두었어요.",
    "cond.engine_failed": "조건은 반영했어요. 추천은 다시 요청해 주세요.",
    # 번호 선택의 코스 계산 실패. 변경안은 열지 않는다.
    "course.failed": "코스를 만들지 못했어요. 잠시 뒤 다시 말씀해 주세요.",
    "course.too_many": "고른 곳이 너무 많아요. 코스에 담을 수 있는 만큼만 다시 골라 주세요.",
    # 목적지 저장. 못 찾으면 함께 말한 조건도 저장하지 않는다.
    "dest.set": "{name}, 목적지로 저장했어요.",
    "dest.not_found": "그 곳을 찾지 못해서 아무것도 저장하지 않았어요. 장소 이름을 다시 말씀해 주세요.",
    "dest.failed": "목적지를 저장하지 못했어요. 잠시 뒤 다시 말씀해 주세요.",
}

# 조건 변경으로 열린 변경안을 닫았을 때(stale): 앞에 알림을 붙이고 질문은 하지 않는다.
CLOSED_NOTICE = "조건이 바뀌어 그 안은 닫았어요. "
_TEMPLATES["error.proposal_stale"] = "조건이 바뀌어 그 안은 닫았어요."

# 명세 시연 카페·직행·회고·날씨 재확인(app/rest.py, TRAVEL_DEMO_FLOW=spec). 시각·분은 M5 값을 끼우기만 한다.
# 상태 묻기 코스 답(app/status.py): 저장된 확정 일정의 도착·귀가 예정을 끼우기만 한다
_TEMPLATES["status.itinerary.none"] = "아직 확정한 코스가 없어요."
_TEMPLATES["status.itinerary.next_home"] = "다음은 {name:이에요}. {arrive}에 도착 예정이에요. 귀가는 {home} 예정이에요."
_TEMPLATES["status.itinerary.next"] = "다음은 {name:이에요}. {arrive}에 도착 예정이에요."
_TEMPLATES["status.itinerary.next_late_home"] = "다음은 {name:이에요}. 귀가는 {home} 예정이에요."
_TEMPLATES["status.itinerary.next_only"] = "다음은 {name:이에요}."
_TEMPLATES["status.itinerary.home"] = "남은 방문지는 없어요. 귀가는 {home} 예정이에요."
_TEMPLATES["status.itinerary.done"] = "남은 방문지는 없어요."
_TEMPLATES["rest.offer"] = "돌아가는 길에 {place} 쪽은 어떠세요? 들르면 {eta}에 도착해요."
_TEMPLATES["rest.wait_changed"] = "지금은 카페에서 {wait}분을 기다려야 해요. 그러면 {eta} 도착이에요."
_TEMPLATES["rest.offer.announce"] = "돌아가는 길에 {place}에 들르면 {eta}에 도착해요."
_TEMPLATES["rest.compare"] = ("바로 가면 {direct}에 도착해요. 카페에 들르면 이동에 {drive}분, 머무는 데 {stay}분, "
                             "대기 {wait}분이라 {eta} 도착이에요. 들를까요?")
_TEMPLATES["clarify.visit_rest"] = "카페에 들를까요?"
_TEMPLATES["rest.none"] = "지금은 들를 만한 카페를 찾지 못했어요."
_TEMPLATES["rest.later"] = "{place:는} 다음에 갈 곳으로 남겨 둘게요. 바로 돌아갈까요?"
_TEMPLATES["rest.later.noq"] = "{place:는} 다음에 갈 곳으로 남겨 둘게요."
_TEMPLATES["answer.direct"] = "바로 돌아갈게요. {eta}에 도착해요."
_TEMPLATES["answer.direct.cancel"] = "알겠어요."
_TEMPLATES["answer.rating"] = "기억해 둘게요."
_TEMPLATES["answer.rating.skip"] = "알겠어요. 다음에 들려주세요."
_TEMPLATES["ack.end_trip.rating"] = "여행을 마칠게요. 오늘 들른 곳 중에 어디가 제일 좋았어요?"
_TEMPLATES["ask.confirm_advisory"] = "야외에 도착할 때 비 예보가 있어요. 그대로 갈까요?"
# 말 이해 ④: LLM이 그럴듯하게만 읽은 변경 말의 확인 질문(app/likely.py). 슬롯 값은 읽지 않는다
_TEMPLATES["ask.likely.set_condition"] = "말씀하신 대로 조건을 바꿀까요?"
_TEMPLATES["ask.likely.select_candidate"] = "말씀하신 곳으로 코스를 만들까요?"
_TEMPLATES["ask.likely.edit_plan"] = "말씀하신 대로 코스 초안을 고칠까요?"
_TEMPLATES["ask.likely.set_destination"] = "말씀하신 곳을 목적지로 할까요?"
_TEMPLATES["answer.likely.no"] = "알겠어요. 다시 말씀해 주세요."
# 계산 실패 사유별 문장(app/pipeline.py ENGINE_FAILURE_REASONS). 숫자·시각은 넣지 않는다.
_ENGINE_REASONS = {
    "provider_unavailable": "바깥 정보를 지금 가져올 수 없어요.",
    "provider_rate_limited": "요청이 많아서 바깥 정보를 잠시 가져올 수 없어요.",
    "timeout": "추천을 찾는 데 시간이 너무 오래 걸렸어요.",
}
for _reason, _why in _ENGINE_REASONS.items():
    _TEMPLATES["rec.engine_failed." + _reason] = _why + " 잠시 뒤 다시 요청해 주세요."
    _TEMPLATES["cond.engine_failed." + _reason] = "조건은 반영했어요. " + _why + " 추천은 잠시 뒤 다시 요청해 주세요."
    _TEMPLATES["cond.engine_failed." + _reason + ".closed"] = CLOSED_NOTICE + _TEMPLATES["cond.engine_failed." + _reason]
_TEMPLATES["rec.many.closed"] = CLOSED_NOTICE + _TEMPLATES["rec.many.noq"]
for _base in ("rec.none", "rec.one", "rec.top", "rec.violated", "rec.unknown", "cond.applied", "cond.kept_itinerary", "cond.engine_failed", "dest.set"):
    _TEMPLATES[_base + ".closed"] = CLOSED_NOTICE + _TEMPLATES[_base]

# 시각 조건(LLM PR 3b). 시각 말({first}·{second}·{readback})은 서버 core(app.times)가 만든 값이다.
# {first}·{second}에는 말끝까지 들어 있다("오후 3시요", "30분이요", "자정이요").
_TEMPLATES["ask.time_choice"] = "{first}, {second}?"
_TEMPLATES["clarify.time_choice"] = "오전인지 오후인지 붙여서 다시 말씀해 주세요."
_TEMPLATES["clarify.time_choice.noon"] = "낮인지 밤인지 붙여서 다시 말씀해 주세요."
_TEMPLATES["cond.time_order"] = "도착 시각보다 이른 귀가 시각이에요. 다시 말씀해 주세요."
_TEMPLATES["cond.time_order.arrive"] = "귀가 시각보다 늦은 도착 시각이에요. 다시 말씀해 주세요."
# 함께 말한 다른 조건은 반영하고 애매한 시각만 묻는다(".applied"). 열린 변경안이 있으면 질문 없이(".closed").
for _id in ("ask.time_choice", "clarify.time_choice", "clarify.time_choice.noon"):
    _TEMPLATES[_id + ".applied"] = "조건을 반영했어요. " + _TEMPLATES[_id]
for _id in ("clarify.time_choice.applied", "clarify.time_choice.noon.applied"):
    _TEMPLATES[_id + ".closed"] = CLOSED_NOTICE + _TEMPLATES[_id]
# 시각을 바꾼 조건 문장: 앞에 되읽기("도착은 오후 3시까지로 할게요.")를 붙인다(app/pipeline.py TIME_READBACK_BASES).
# ".time"(시각만 바꿈)은 "조건을 반영했어요."·"조건은 반영했어요."를 되읽기로 갈음하고, ".time_all"(다른 조건도 바꿈)은
# 그대로 둔다. ".past"는 되읽기 뒤에 "이미 지난 시각이라 다음에 오는 그 시각으로 볼게요."를 붙인다.
_PAST = "이미 지난 시각이라 다음에 오는 그 시각으로 볼게요. "
for _id in [t for t in list(_TEMPLATES) if t.startswith(("rec.many", "rec.one", "rec.none", "rec.top", "rec.violated", "rec.unknown", "cond.applied",
                                                        "cond.kept_itinerary", "cond.engine_failed", "dest.set"))
            or ".applied" in t]:
    _all = _TEMPLATES[_id]
    _only = _all.replace("조건을 반영했어요.", "").replace("조건은 반영했어요.", "").replace("  ", " ").strip()
    for _kind, _rest in ((".time", _only), (".time_all", _all)):
        _TEMPLATES[_id + _kind] = ("{readback}로 할게요. " + _rest).strip()
        _TEMPLATES[_id + _kind + ".past"] = ("{readback}로 할게요. " + _PAST + _rest).strip()

# 준비 질문을 잇는 문장(app/prep.py CHAIN_IDS): 앞 문장 + ".ask_<키>" = 앞 문장 + 그 질문.
PREP_ASK = {"companions": "누구와 함께 가세요?", "mood": "오늘은 어떤 여행이 끌리세요?", "return_by": "언제까지 집에 돌아오면 될까요?"}
for _base in ("prep.set", "prep.skip", "prep.no_destination", "cond.applied", "cond.applied.time", "cond.applied.time_all",
              "cond.applied.time.past", "cond.applied.time_all.past"):
    for _key, _ask in PREP_ASK.items():
        _TEMPLATES[_base + ".ask_" + _key] = _TEMPLATES[_base] + " " + _ask
# 대본 02·03: 보기 답(prep.set) 뒤에는 다음 질문만 말한다(고른 보기는 화면이 보여 준다).
for _key, _ask in PREP_ASK.items():
    _TEMPLATES["prep.set.ask_" + _key] = _ask

# 대본 05: 화면의 코스 미리보기(POST /v1/itineraries)로 연 초안을 읽어 주는 한 줄(proposal.open의 announce, app/course_speech.py).
# ID = "course.preview" + 있는 부분의 꼬리(차례대로 .saved, .home, .via_saved 또는 .via). 시각은 app.times.label 글이다.
COURSE_PREVIEW = "course.preview"
COURSE_PREVIEW_PARTS = (
    (".saved", "찜해 두셨던 {saved:을} 넣었어요."),
    (".home", "지금 코스로는 {home}에 돌아와요."),
    # 장소와 시각을 두 문장으로(문장마다 값 하나라 미리 만든 소리를 쓸 수 있다: scripts/enumerate_pregen_texts.py)
    (".via_saved", "찜해 두신 {via}에 들를 수 있어요. 그러면 {home_via}에 돌아올 예정이에요."),
    (".via", "가는 길에 {via}에 들를 수 있어요. 그러면 {home_via}에 돌아올 예정이에요."),
)


def _preview_ids():
    parts = dict(COURSE_PREVIEW_PARTS)
    for saved in ("", ".saved"):
        for home in ("", ".home"):
            for via in ("", ".via_saved", ".via"):
                keys = [k for k in (saved, home, via) if k]
                if keys:
                    yield COURSE_PREVIEW + "".join(keys), " ".join(parts[k] for k in keys)


for _id, _text in _preview_ids():
    _TEMPLATES[_id] = _text

TEMPLATE_IDS = tuple(_TEMPLATES)


# 조사: 앞말의 받침에 맞춰 고른다. (받침 있음, 받침 없음). "으로"는 ㄹ 받침도 "로"다.
_PARTICLES = {"이에요": ("이에요", "예요"), "을": ("을", "를"), "는": ("은", "는"), "와": ("과", "와"), "으로": ("으로", "로")}
_RIEUL = 8  # 종성 ㄹ의 번호


def particle(word: str, spec: str) -> str:
    """word 뒤에 조사를 붙인다(spec은 _PARTICLES의 키). 한글이 아니면 받침 없음으로 본다."""
    with_final, without = _PARTICLES[spec]
    last = ord(word[-1]) - 0xAC00 if word else -1
    final = last % 28 if 0 <= last < 11172 else 0
    if spec == "으로" and final == _RIEUL:
        final = 0
    return word + (with_final if final else without)


class _Word(str):
    """"{name:이에요}"·"{name:을}"·"{name:와}"·"{name:으로}"는 앞말의 받침에 맞춰 조사를 붙인다(particle)."""

    def __format__(self, spec: str) -> str:
        if spec not in _PARTICLES:
            return super().__format__(spec)
        return particle(str(self), spec)


def render(template_id: str, values: Dict[str, Any]) -> str:
    """템플릿 ID와 값으로 문장을 만든다. 모르는 ID, 모자란 값은 오류다(조용히 빈 문장을 만들지 않는다)."""
    if template_id not in _TEMPLATES:
        raise KeyError("알 수 없는 template_id: " + template_id)
    try:
        words = {k: _Word(v) if isinstance(v, str) else v for k, v in values.items()}
        return _TEMPLATES[template_id].format(**words)
    except KeyError as missing:
        raise ValueError("{}에 필요한 값이 없습니다: {}".format(template_id, missing)) from None
