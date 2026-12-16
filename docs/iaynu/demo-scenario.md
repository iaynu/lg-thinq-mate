# 시연 시나리오 대본과 통합 테스트

테스트: `server/tests/test_demo_scenario.py`(대본), `server/tests/test_prep_flow.py`(새 시작 흐름과 버튼=음성 동등성).
사용자 문장을 한 줄씩 서버(규칙 처리 + fixture 엔진)에 흘린다. LLM·STT·TTS는 부르지 않는다.
계약 1.5.3부터 시연은 UI 기준본의 3질문 흐름으로 시작한다: 목적지 없이 누구와(동행) → 분위기 → 귀가 시각을 묻고,
세 답이 모이면 서버가 바로 추천한다. 질문 순서는 서버 `server/app/prep.py`의 `ORDER` 한 곳에서 정한다.
목적지 우선 흐름(목적지 → 도착 시각 → 동행 → 분위기)은 지우지 않았고 같은 테스트가 두 흐름을 모두 돈다.

## 대본(본 흐름: `test_main_flow_from_start_to_end[three_questions]`)

| # | 사용자 문장(또는 동작) | 기대 응답 종류 | 화면 상태 |
|---|---|---|---|
| 1 | "여행 모드로 가자" | ack.start_travel + 동행 질문("누구와 함께 가세요?") | 모드 travel, 여행 시작(목적지 없음) |
| 2 | "혼자"(또는 [혼자] 버튼) | prep.set.ask_mood + 분위기 질문 | 원장 companions=solo |
| 3 | "여유롭게"(또는 [휴식] 버튼) | prep.set.ask_return_by + 귀가 시각 질문 | 원장 mood=relaxed |
| 4 | "여섯 시까지 돌아와야 해"(또는 [오후 6시] 버튼) | rec.*.time(되읽기 + 추천, 질문 없음) | 원장 return_by=18:00, 후보 목록 생김 |
| 5 | "비 오면 실내로" | rec.*(후보 목록이 있어 다시 추천) | 원장 weather |
| 6 | (버튼) 코스 초안: 본 흐름 테스트는 실내 두 곳(가상 소금빵 빵집·가상 전시관)을 이름으로 고른다 | 열린 초안 | 확정 버전 0 |
| 7 | "순서 바꿔줘" | revise.reordered + 확정 질문 | 새 초안, 옛 초안 stale |
| 8 | 옛 초안을 보며 "응" | 승인 아님 | 새 초안 그대로 open |
| 9 | "응"(새 초안) | ack.approved | 확정 버전 1 |
| 10 | "응" 한 번 더 | clarify.no_question | 버전 그대로 |
| 11 | "다음 목적지로 가자" | ack.depart | progress.stop_index 1, 버전 그대로 |
| 12 | (비 상황 주입) | 서버가 고른 코스(`course_pick`, 화면 [코스 만들기] 또는 "코스 만들어 줘")는 [강변 산책로, 전시관, 빵집]이라 출발 전에 비를 주입하면 야외 첫 곳 때문에 trigger rain 변경안 [빵집, 전시관, 강변 카페]이 생긴다 → "아니" 거절(버전 그대로) 또는 질문 → "응" 수락(버전 +1). 본 흐름 테스트의 코스(실내 두 곳을 이름으로 고름)는 변경안 없음. 테스트 `test_rain_proposal_on_the_course_pick_course_of_the_three_question_flow` |
| 13 | "케어 모드로 바꿔줘" → "유지해" | ack.mode_care.ask → ack.trip_kept | 모드 care, 여행 active |
| 14 | "여행 모드로 가자" | ack.resume_travel | 하던 여행 이어서 |
| 15 | "여행 끝내줘" | ack.end_trip | 여행 ended, 모드 daily |

목적지 우선 흐름(`[destination_first]`): 화면이 목적지 질문(`POST /ask key=destination`)을 건 뒤 "양평" → dest.set.ask_arrive,
"열한 시까지" → cond.applied.time.ask_companions, "혼자" → prep.set.ask_mood, "여유롭게" → rec.*(귀가 시각은 묻지 않는다),
"여섯 시까지 돌아와야 해"·"비 오면 실내로" → rec.*. 코스는 가상 전시관·가상 강변 산책로라 비 변경안이 생긴다.

## 새 시작 흐름 규칙(`test_prep_flow.py`, `test_prep_voice.py`)
- 버튼 경로(POST /v1/trips → POST /ask → 보기 버튼 터치 턴)와 음성 경로("여행 모드" → 말 답)는 같은 원장·같은 후보 목록·같은 응답 종류에 닿는다. 섞어도 같다.
- 이미 아는 답(원장에 있는 키)은 건너뛴다. 모두 알면 첫 답 뒤에 바로 추천한다.
- 처음부터 다시(`POST /ask` key 없음)는 아는 답도 다시 묻는다(질문 ID 끝 `:again`). 같은 값으로 답해도 다음 질문으로 간다.
- 건너뛰기([건너뛰기]·"건너뛰어")는 원장에 넣지 않고 다음 질문으로 간다. 마지막 답이 건너뛰기여도 추천한다.
- 귀가 시각이 애매하면(12시) 낮·밤을 되묻고, 그 답 뒤에 바로 추천한다.
- 답한 질문의 늦은 버튼, 처음부터 다시 뒤의 옛 버튼은 받지 않는다(clarify.question_gone). 같은 턴 재전송은 한 번만 반영된다.
- 코스 담기 상한: `POST /v1/itineraries`는 목적지와 합쳐 4곳(`MAX_STOPS`) 이하다. 목적지가 있으면 3곳. 넘으면 422 `VALIDATION_ERROR`. 말로 여러 번호를 골라도 같은 규칙(`test_parity.py` 두 줄).
- 서버가 골라 둔 코스: 추천 응답의 `course_pick`(최대 3곳, 위반 없는 곳을 취향 점수 순)으로 화면 [코스 만들기]가 `POST /v1/itineraries`를 부른다. 말로는 "코스 만들어 줘"(같은 후보, 같은 초안. `test_contract_153_ui.py`, `test_parity.py`). 맞는 곳이 없으면 코스를 만들지 않고 안내한다.

## 승인 안전 불변식(테스트)
- 질문도 본 안도 없는 "응"은 아무것도 승인하지 않는다.
- 첫 "응"은 확정 질문만 걸고 두 번째 "응"이 승인한다(고치기 응답은 이미 질문을 걸어 한 번).
- 닫힌(stale) 옛 안을 보며 한 늦은 "응"이 새 초안을 승인하지 않는다.
- "들렀다 가자"는 사용자 초안을 승인하지 않는다.
- 모드를 나갈 때 여행은 질문 없이 끊기지 않고, 질문은 한 번만 나온다("응"은 유지, "종료해"는 종료).
- 비 변경안: 수락은 질문 → 응 → 확정(버전 +1), 거절은 버전 그대로.

## 관찰한 동작(막힌 단계 아님, 알아 둘 것)
- 버튼으로 새 초안을 만들어도 앞의 열린 초안은 닫히지 않는다. 앞 초안을 보며 "응"하면 그 안이 승인된다(그러면 새 초안이 stale).
- 시연 데이터의 근처(nearby) 후보는 코스 밖 저장 장소 "가상 소금빵 빵집" 하나뿐이다. 한 번 들르면 더 없다(테스트가 확인).
- 규칙만 도는 환경에서 "경주 가자" 같은 목적지 말은 목적지 질문이 걸려 있을 때만 규칙이 받는다. 질문 없이 한 말은 LLM이 `set_destination`으로 옮겨야 목적지 확정 길을 탄다.

## 막힌 단계(xfail(strict) 2건(1·3), 개발 C·규칙 요청에 쓴다)
1. 목적지 "경주": fixture 목적지가 "양평" 하나뿐이라 `dest.not_found`. 경주 장소(황리단길·첨성대 등)와 목적지 데이터가 필요하다. `test_blocked_gyeongju_destination`
2. (해결) 준비 질문(분위기·동행)의 음성 답: `app/prep.py`·`nlu/prep_answers.py`, 테스트 `test_prep_voice.py`.
3. 여러 곳 한 번에 고르기("1번이랑 2번"): 번호 규칙은 하나만 받는다. LLM 몫이라 규칙만 도는 이 테스트에선 못 간다(본 흐름은 코스 초안을 버튼으로 만든다). `test_blocked_picking_two_places_by_voice`
4. (참고) "두 번째로 할게"는 규칙이 아니라 되묻기로 끝났다. 번호 선택은 "2번"처럼 닫힌 꼬리만 받는다.
5. (해결) 새 흐름(목적지 없음)에 야외 장소가 없던 문제: 둘러보기(discover) 후보가 생겨 목록에 강변 산책로가 있다. 서버가 고른 코스(`course_pick`)로 비 변경안이 생기고 수락·거절이 된다(대본 12단계). `test_rain_course_place_is_in_the_three_question_list`, `test_rain_proposal_on_the_course_pick_course_of_the_three_question_flow`. 비·근처 변경안의 다른 테스트는 목적지 우선 흐름 코스를 그대로 쓴다.
