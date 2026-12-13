# 계약 1.4 묶음 설계서 (Fable, 2026-12-13, 요약본)

기준: main d7d6aef(PR #21 병합 뒤), `CONTRACT_VERSION = "1.3.0-draft"` → `"1.4.0-draft"`. 코드는 고치지 않았고 설계만 했다. 아래 모양을 임시 사본에 넣고 전체 테스트를 돌리니 동작 테스트 1429개는 그대로 통과했고, 손볼 것은 계약 관리용 테스트 4곳과 생성물 3개뿐이었다(확인함).
원문은 Fable의 답장이며, 이 문서는 팀이 읽기 쉽게 줄인 것이다. 주인 결정(care·일상은 전환만, 모드 변경 시 여행 유지 여부를 한 번 묻기, 목적지 먼저 → 도착 시간)을 반영했다.

## 0. 결론
1. 계약 1.4는 전부 "더하기"라 PR 한 개로 낼 수 있다.
2. **모드 전환**: 말한 즉시 모드를 바꾸고, 진행 중인 여행이 있고 여행 모드에서 나가면 "여행은 그대로 둘까요?"를 한 번 묻는다. 답이 없으면 유지(종료는 되돌릴 수 없으므로).
3. **도착 시간**: 새 조건 키 `arrive_by`를 만들고 `return_by`(귀가 시각)와 합치지 않는다. 시간 질문은 하나만: 목적지가 있으면 도착 시각, 목적지가 없다고 하면 귀가 시각(개정안 FR-04 그대로).
4. 요청에 없지만 필요해 더한 것 6가지: 의도 `answer`("응"이 유지로 읽히려면 승인이 아닌 그릇이 필요), 질문 종류 `condition_value`("세 시"가 도착인지 귀가인지는 무엇을 물었는지로만 정해짐), `PendingQuestion.choices`·`target_id`·`condition_key`, `TurnCreate.choice`(보기 버튼을 터치 턴으로 보내 음성 답과 같은 길을 타게 함), `Candidate.detour_min`("거기까지 몇 분"과 "들르면 몇 분 늦나"를 구분), `set_destination` 슬롯 `mode` → `area`(`mode`는 세션 모드를 뜻하게 되므로).

## 1. 의도 (18 → 21)
| 의도 | 슬롯 | 같은 일을 하는 버튼 |
|---|---|---|
| `set_mode`(새) | `mode: travel\|care\|daily` | `PUT /v1/sessions/{id}/mode` |
| `ask_status`(새) | `what: mode\|conditions\|saved\|memory\|itinerary` (읽기 전용) | 각 GET |
| `answer`(새) | `value`: 걸린 질문의 `choices[].value` 중 하나 | 터치 턴의 `choice` |
| `start_travel` | `place?`, `conditions?` | `PUT …/mode`, `POST /v1/trips` |
| `set_destination` | `place`, `area?: both\|on_route\|near_destination`, `conditions?` | `POST /v1/trips/{id}/destination` |
| `forget` | `target: memory\|saved_place` | `DELETE memory`, `DELETE places` |
| `set_margin` | `margin`, `amount`, `key?: return_by\|arrive_by` | `PATCH conditions` |

- "여행 모드" 들어가는 말의 정답은 `start_travel`(골든셋 그대로). care·daily로 갈 때는 `set_mode`.
- **"여행 모드 꺼줘"는 `end_trip`이 아니라 `set_mode{daily}`**(모드를 나가는 말). 여행을 끝내는 말은 "여행 끝내줘"(`end_trip`).
- 슬롯 모양을 schemas.py 모델(`SetModeSlots` 등)과 `SLOT_MODELS` 표로 둔다(LLM 연결 전 필수였던 슬롯 모델이 여기서 해결됨).
- 짧은 답이 무엇이 되는지는 걸린 질문 종류가 정한다: `approve_proposal`이면 approve/reject/hold, `mode_switch`면 `answer{keep|end}`, `place_confirm`이면 `answer{yes|no}`, 그 밖은 "다른 말로 답해 주세요".

## 2. 질문 종류와 mode_switch 흐름
- 새 종류: `place_confirm`, `rating`, `mode_switch`, `destination`, `condition_value`. `PendingQuestion`에 `choices`(value+label), `target_id`, `condition_key` 추가. 새 종류의 `question_id`는 대상까지 넣어 만든다(예: `mode_switch:<trip_id>`). 유효 조건에 "물었을 때의 모드와 지금 모드가 같다"를 더한다.
- `place_confirm`·`rating`은 이름만 지금 정하고 흐름은 뒤 단위에서 만든다.

| 단계 | 일어나는 일 |
|---|---|
| ① 모드 변경 말·버튼 | 모드를 **즉시** 바꾸고 `mode.changed` 이벤트. 여행은 그대로 |
| ② 여행이 진행 중이고 여행 모드에서 **나가는** 경우만 | "진행 중인 여행은 그대로 둘까요?" (`mode_switch`, 보기 keep·end) |
| ③ "응"·"유지해"·[유지] | 아무것도 바꾸지 않음. 이 여행은 유지로 정해짐 |
| ④ "아니"·"끝내줘"·[종료] | 안전 조건을 통과하면 `POST /v1/trips/{id}/end`와 같은 종료 연산 |
| ⑤ 무응답·다른 말 | 유지. 질문은 버림 |

- 종료는 승인 수준으로 조심한다: 확신도 0.9 이상, 끼어들기 아님, 걸린 질문이 바로 이 질문일 때만. 버튼은 `observed.question_id`가 맞아야 함. 어긋나면 유지하고 "끝내려면 '여행 끝내줘'라고 말해 주세요".
- 한 여행에 한 번만 묻는다(유지로 정한 여행은 다음에 나갈 때 한 줄 안내만). 여행 모드로 돌아올 때는 묻지 않고 "하던 여행을 이어서 할게요". 일상↔care는 묻지 않는다.
- 승인 "응"과의 충돌 방지 3겹: M2(질문 종류가 `approve_proposal`일 때만 approve), 라우터(`answer`는 질문 종류별 처리로만), 게이트(승인은 세션 모드가 travel일 때만).
- 모드를 나갈 때: 열린 변경안은 그대로(여행 모드 밖에서는 말로 승인 불가), 걸린 질문은 버림, 선제 안내는 읽지 않고 기록. 돌아오면 "확정을 기다리는 변경안이 하나 있어요" 한 줄.
- **새로 만들어야 하는 장치**: 턴 없이 묻는 질문(버튼으로 모드를 바꿔도 "응"이 통하게)을 세션 상태에 등록하고 이벤트의 `announce`로 읽어 주는 장치. `announce`는 계약에 있지만 서버 코드에서 쓰이지 않는다(확인함). `place_confirm`·`rating`·선제 안내도 같은 장치를 쓴다.

## 3. 모드 상태·REST·WS
- `SessionState{session_id, mode, mode_version, active_trip_id, updated_at}`: M6 세션 상태(Trip과 분리). `GET /v1/sessions/{id}`, `PUT /v1/sessions/{id}/mode`(`ModeChange` → `ModeChangeResult{session, trip, question, replayed}`), WS `mode.changed`(이벤트 9 → 10종).
- 처음 모드는 `daily`. `POST /v1/trips`가 모드도 travel로 바꿔 옛 화면 흐름은 그대로 동작. "여행 끝내줘"로 끝내면 모드는 `daily`.
- `UnderstandContext.mode`(기본 travel), `TurnContext.mode`.
- 모드별 허용: travel은 전부. care·daily는 `set_mode`, `start_travel`, `answer`(걸린 질문 있을 때), `end_trip`(유지 중인 여행 있을 때), `ask_status{what: mode}`만. 안 되는 말에는 "그건 여행 모드에서 할 수 있어요. '여행 모드'라고 말해 주세요." (`refused`, `INVALID_STATE`). 이 검사는 라우터가 아니라 **core 연산 안**에 둔다(버튼도 같은 규칙). 조회·종료·영상/찜/기억 관리·시연 주입은 모드와 무관.

## 4. 목적지
- `Destination{place_id, name, search_area, lat?, lng?}`(조건 원장 `destination` 값), `DestinationSet`(`POST /v1/trips/{id}/destination`: `query` 또는 `place_id`, `set` 조건 함께), `DestinationResult{status: set|choose|not_found, ledger, destination, question}`. `Observed.question_id`, `TurnCreate.choice`.
- **"목적지 확정" 연산 하나**를 음성·버튼이 같이 부른다: 기준 버전 확인 → M7 장소 검색(엔진 호출 규칙) → 1곳이면 저장(함께 온 조건과 한 번의 원장 반영), 2~3곳이면 `destination_choice` 질문, 0곳이면 안내.
- 확정된 목적지만 원장에 들어간다: `PATCH conditions`의 `set`에 `destination`이 오면 `VALIDATION_ERROR`(지우기는 허용). 지금은 버튼이 "양평" 글자를 그대로 저장한다(확인함).
- 보기 버튼은 터치 턴(`choice` + `observed.question_id`)으로 보내 M2를 거치지 않고 `answer` 의도로 음성과 같은 길을 탄다.

| 사용자 | 시스템 |
|---|---|
| "여행 모드" | 여행 시작, "어디로 가세요?" |
| "양평" | 1곳이면 저장, "양평에 몇 시까지 도착하면 될까요?" (`condition_key: arrive_by`) |
| "세 시까지" | `arrive_by` 저장 후 바로 추천: "가는 길에 찜하신 ○○…, 목적지 근처에는 △△…" |
| "정해진 데 없어" | 목적지 "제한 없음", 시간은 개정안대로 "몇 시까지 돌아오실까요?" |

## 5. 도착 시간
- 새 키 `arrive_by`(목적지 도착 시각), 기존 `return_by`(귀가 시각)와 별개. `"HH:MM"` 24시간으로 고정하고 core가 버튼·음성 양쪽에서 검사(PR #21에서 말한 "18:00과 여섯 시" 문제를 닫음). 오전·오후를 말하지 않은 시각은 core가 `clock.now()` 기준 "지금 이후 가장 가까운 시각"으로 정함.
- 둘 다 받되 질문은 하나만. 둘 다 있으면 둘 다 판정하고 `arrive_by >= return_by`면 저장 거절.
- 여유(`margin_min`)를 `arrive_by`에도 같은 규칙(기본 10분)으로 적용 권장(개발 C 확인).
- 한 턴은 원장을 한 번만 바꾼다. "양평 3시까지" = `set_destination{place, conditions:[arrive_by]}` 한 번에. 양평이 2~3곳이면 이 턴은 `arrive_by`만 저장하고 목적지는 보기 질문.
- 시각이 어느 키인지: ① "돌아오·귀가·집에" → `return_by` ② "도착"이거나 목적지와 함께 → `arrive_by` ③ 걸린 질문의 `condition_key` ④ 그래도 모르면 되묻기.
- 지금 규칙 계층은 시각·장소 표현을 전혀 읽지 못한다(확인함). 첫 질문 두 개에 말로 답하려면 시각·장소 규칙이나 LLM 연결이 먼저 필요. 시각은 결과가 늘 같으므로 규칙으로 처리 권장.
- 개정안과 달라지는 곳: 3-1 시나리오(핵심 질문 1개 → 2개), 귀가→도착 표현, 4-3 조건 키 목록(`arrive_by` 추가), `margin_min` 적용 범위, 13-5 C-12 목적지 인식(발화에서 뽑기 → 먼저 묻기), 5장 비교 벤치마크 과제.

## 6. 후보 출처
- `PlaceSummary{name, data_source: video|team|kto|kakao, as_of?, category?}`, `Candidate`에 `place?`, `travel_min?`(지금 위치에서 몇 분), `detour_min?`(들르면 목적지 도착이 몇 분 늦나), `area?: on_route|near_destination`. 새 칸은 모두 선택 칸으로 시작하고(지금 고정 데이터·테스트가 깨지지 않게), 개발 C의 진짜 추천이 붙을 때 `place`를 필수로 올린다.
- `origin`은 왜 추천했나, `area`는 어디에 있나, `place.data_source`는 정보가 어디서 왔나. 관광공사 후보는 `origin: destination_area`. `preloaded`는 영상 분석 실패 대체 전용.
- `place_id` 접두어 `kakao:`, `kto:`. 1.4에서는 주석과 판별 함수만, 검사는 개발 B 데이터가 들어올 때. 같은 곳이 둘 다 있으면 카카오 ID를 대표로(B·C 확인).
- 숫자는 M4만 채운다(규칙 4). 문장에서는 찜인지·어디에 있는지만 말하고 제공처·기준일은 카드에 둔다. 영상에서 온 곳이 아니면 "영상에서 찾은 곳"이라고 하지 않는다.

## 7. 동등성 테스트·골든셋
- `test_parity.py`: 동작 하나당 같은 세계를 둘 만들어 하나는 버튼(REST 또는 `choice` 터치 턴), 하나는 음성(정해진 의도를 파이프라인에)으로 실행해 비교. 같아야 하는 것: 세션 모드, 여행 상태, 조건 원장 내용과 버전 증가폭, 후보 목록 버전, 변경안 상태, 확정 일정 버전, 나간 이벤트 종류. 달라도 되는 것: ID, 시각, `source`, `input_mode`, 음성 답 문장. 거절(낡은 버전, 닫힌 변경안, 여행 모드 밖)의 오류도 같아야 한다. 상태를 바꾸는 REST와 의도가 표에 한 번씩 다 나오는지 검사.
- 골든셋 v1: 항목에 `context`(모드, 걸린 질문 종류·보기·`condition_key`, 여행 유무, 열린 변경안 수)를 더한다. 발화 추가 약 44개: `set_mode` 6, `ask_status` 5, 목적지 붙인 시작 3, 목적지+시각 5, 도착/귀가 구분 6, 질문 종류별 답 10, 승인이 아니어야 하는 "응" 5, `forget.target` 4. 기존에서 고칠 것: "여행 모드 꺼줘" 정답, `set_destination` 슬롯 `mode` → `area`, 시각 값("여섯 시까지" → "18:00").

## 8. 구현 분담과 순서
| 순서 | PR | 내용 | 맡길 곳(제안) |
|---|---|---|---|
| 0 | 계약 1.4 (1개) | schemas.py, 새 경로 3개를 고정 응답으로 선언, 고정 데이터, 생성물 3개, 테스트 4곳, BRIDGE.md 규칙 | Opus, Fable 검토 |
| 1 | 3-B4 | 기존 계획 그대로 | 기존대로 |
| 2 | 서버 ① 세션·모드 | 세션 상태, GET·PUT, `mode.changed`, 컨텍스트 mode, core 모드 검사, `set_mode`·`start_travel`, 동등성 테스트 틀 | Sonnet |
| 3 | 서버 ② 질문 답 | `answer`, `choice`, `question_id`, 턴 없이 묻는 질문 등록과 `announce`, mode_switch 흐름 | Opus, Fable 검토 |
| 4 | 서버 ③ 목적지·도착 시각 | 목적지 확정 연산·REST, 질문 3종, `arrive_by`, 시각 형식, 첫 질문 흐름 | Opus, Fable 검토 |
| 5 | 서버 ④ 후보 출처 | 고정 후보에 새 칸 채우기, "가는 길/목적지 근처" 문장, 출처별 지표 | Sonnet |
| 6 | 나머지 | `ask_status`, `forget.target`, 빠진 REST | Sonnet |
| 병행 | 규칙·골든셋 | 모드 발화 규칙, 시각 표현 규칙, 골든셋 v1 | Sonnet(Hiku와 협의) |

호환: 새 칸은 모두 선택 칸이라 옛 화면은 그대로 동작. **새 화면 → 옛 서버**는 `choice`·`question_id`·`PUT mode`에서 422/404가 나므로 **서버를 먼저 배포**. 옛 화면이 목적지를 조건 PATCH로 보내면 서버 ③ 뒤부터 거절됨(UI 확인 필요). BRIDGE.md에 "모르는 이벤트 종류와 질문 종류는 무시한다"를 추가.

## 9. 먼저 확인받을 것 / 그 전에 시작해도 되는 것
- **주인**: ① mode_switch 질문을 여행당 한 번만 할지(권장) ② "아니" 한마디로 여행을 끝내도 되는지(권장: 된다, 승인 수준 안전 조건) ③ "여행 모드 꺼줘"를 종료가 아닌 모드 나가기로 읽을지(권장: 모드 나가기) ④ 처음 모드를 일상으로 둘지(권장) ⑤ 목적지가 없다고 하면 귀가 시각을 묻는 옛 흐름을 남길지(권장: 남김) ⑥ 개정안 문구·비교 과제를 바꿀지(권장: 바꿈).
- **개발 B**: 목적지 좌표 저장 가능 여부(K-02), 장소 검색 함수 모양(최대 3곳, 순서, 제한 시간), 관광공사 ID·기준일 단위. **개발 B·C**: 같은 곳의 대표 ID. **개발 C**: `travel_min`·`detour_min`의 뜻과 `area` 값 이름, `arrive_by` 판정과 여유. **UI**: 보기 버튼을 터치 턴(`choice`)으로, 목적지를 조건 PATCH로 보내지 않기, 모르는 이벤트 무시, `announce` 읽어 주기, 카드 출처·기준일.
- **확인 전에 시작해도 되는 것**: 계약 PR 초안, 의도 3개·질문 종류, 모드 상태·REST·WS(서버 ①), `answer`·`choice`·`question_id`(서버 ②), 동등성 테스트 틀, 시각 표현 규칙, 골든셋 v1 형식. **확인 뒤에 굳힐 것**: `Destination.lat/lng`(B), 후보의 새 칸 이름과 뜻(C), 도착 시각 여유(C), `place_id` 접두어 검사(B). 개발 C의 답이 늦으면 후보 칸만 다음 버전으로 떼고 나머지를 먼저 병합한다.

## 확인 범위
- 직접 실행: 계약 모양을 사본에 넣고 전체 테스트(처음 7개 실패 → 생성물 재생성 후 4개 실패(계약 관리용) → 1432개 통과), 생성물 변화량, 옛·새 모델 호환 7가지, 옛 서버의 422·404, 승인 질문이 아닌 질문에서 "응·아니·나중에"가 변경안·일정을 바꾸지 않는 것, 규칙 계층이 시각·장소 표현을 못 읽는 것, 옛 서버가 `destination: "양평"`을 그대로 저장하는 것.
- 읽기만: 개정안 문구, `TripEnd` 종료 규칙, `QUESTION_RULES`, M7 stub, 생성 스크립트, BRIDGE.md.
- 확인하지 못함: 이 설계의 동작(모드 전환 질문, 목적지 확정 연산, 턴 없이 묻는 질문)은 아직 코드가 없다. Android와 화면 코드가 모르는 이벤트를 실제로 어떻게 처리하는지도 보지 못했다.
