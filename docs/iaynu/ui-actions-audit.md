# ⑥ 화면 동작 조사 메모: 버튼은 되는데 음성이 없는 것

origin/main 8450615 기준. 버튼 = 화면이 부르는 REST, 음성 = `nlu/rules.py`(닫힌 문구)·`nlu/*.py` 규칙과 `pipeline.route` 처리.
프로젝트 원칙: 버튼으로 되는 것은 음성으로도 된다.

| 버튼(REST) | 음성 의도 | 규칙 | 처리(route) | 판정 |
|---|---|---|---|---|
| POST /v1/trips, PUT /v1/sessions/{id}/mode | start_travel, set_mode | 있음(⑤에서 4모드) | `_set_mode` | 됨 |
| PATCH /v1/trips/{id}/conditions | set_condition | 시각·답 규칙 | `_conditions` | 됨 |
| POST …/recommend | recommend | 있음 | `_conditions` | 됨 |
| POST /v1/itineraries (번호 고르기) | select_candidate | 있음 | `_course` | 됨 |
| POST …/decision, …/approve | approve·reject·hold | 있음(확인 질문 거침) | `_decision` | 됨 |
| POST …/revert | revert | 있음 | route | 됨 |
| POST …/end | end_trip | 있음 | `_end` | 됨 |
| POST …/destination | set_destination | LLM 몫(자유 값) | `_destination` | 됨(규칙 없음) |
| POST …/proposals/{id}/revise | edit_plan | 있음(⑦) | `app/revise.py` | 됨 |
| POST …/depart | depart | 있음(⑧) | `app/drive.py` | 됨 |
| POST …/ask (준비 질문) | answer | 서버가 묻는 쪽 | destination 답은 NOT_READY | Opus가 맡음 |
| **화면 동작 12개**(지도·전체 코스·안내 멈춤/재개·후보 전체·추천 이동·검색·소리 끄기/켜기) | ui_action | **없음** | **없음**(NOT_READY) | **음성 없음 ← ⑥ 구현** |
| POST/GET/PATCH/DELETE /v1/memory | (의도 없음) | — | — | 음성 없음. 의도가 스키마에 없어 범위 밖(schemas 수정 필요, 보고만) |
| POST /v1/contents, /v1/places/{id}/confirm, DELETE /v1/places/{id} | (의도 없음) | — | — | 음성 없음. 위와 같다 |
| /v1/metrics, /v1/demo/inject, /v1/eval, STT·speech | — | — | — | 화면 조작이 아니므로 대상 아님 |

## 결론과 구현 범위
- 규칙으로 닫힌 문구가 가능하고 새 연산이 필요 없는 것: 화면 동작 12개. 서버는 `observed.ui_actions` 안의 동작만 통과시켜 `TurnReply.ui_action`으로 화면에 넘기면 된다(스키마에 이미 있다). 서버 상태는 바꾸지 않는다.
- 구현: `nlu/screen_actions.py`(닫힌 문구), `app/screen.py`(처리기), `pipeline.route`에 1줄, `Plan.ui_action` 1칸, 문장 2개.
- 하지 않는 것: memory·contents·places 음성 의도(schemas 변경 필요), 승인·종료 규칙 추가.
