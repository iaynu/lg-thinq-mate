# 1일차 작업 지시문 (개발 A)

목표: **오늘 안에 팀원 4명이 기다리지 않고 일할 수 있게** 스키마 v1 + 서버 뼈대 + 모든 모듈 stub + 브리지 계약을 공유한다.
음성 실험(S1·S2)은 이것을 내보낸 뒤 시작한다.

순서와 의존 관계:

```
① Fable 스키마 검토 ──▶ (A가 확정) ──┬─▶ ② Sonnet 서버 뼈대·stub·계약 생성 ──┐
                                     ├─▶ ③ Sonnet 브리지 계약·가짜 브리지   ├─▶ ⑥ Fable 공유 전 검토 ─▶ 팀 공유
                                     ├─▶ ④ Opus 턴 취소·승인 게이트 핵심    ┤
                                     └─▶ ⑤ Haiku 골든셋 초안·공지문 ───────┘
```

②~⑤는 Orca 워크트리를 나눠 **동시에** 돌린다. `schemas.py`는 ①이 끝난 뒤 A만 고친다.

---

## ① Fable — 스키마 v1 검토 (오전, 30~60분)

```
server/schemas.py는 팀 전체 데이터 계약의 v1 초안이다. docs/iaynu/dev-a-rules.md와 함께 읽고 검토해 줘.
기준 문서: 「길목 → Travel 모드 개정안 v0.3」 4-3 데이터 계약, 4-4 API, 4-5 경계별 계약.
(문서는 저장소에 없다. 개발 A의 PC에 있는 「길목 → Travel 모드 개정안 · 검증 · 레드팀 검토」 HTML을 사용한다.)

확인할 것:
1. 4-3·4-4의 필드, API, WS 이벤트 중 빠졌거나 다르게 옮긴 것
2. 승인 게이트·멱등·STALE_VERSION·request_id/supersedes를 이 스키마로 구현할 수 있는지.
   늦은 응답이 최신 상태를 덮는 경로(R-15)가 스키마 수준에서 막히는지
3. 'TBD(0일차)' 항목마다 추천값과 그 이유
4. 다른 팀원(B, C, UI)이 0일차에 반드시 확정해야 할 항목 목록

파일은 고치지 말고, 결과를 docs/iaynu/schema-v1-review.md에 "반드시 수정 / 권장 / 0일차 질문" 세 묶음으로 정리해 줘.
```

→ A가 검토 결과를 보고 `schemas.py`를 직접 확정한다.

---

## ② Sonnet — 서버 뼈대 + 전 모듈 stub + 계약 자동 생성 (워크트리 `wt-core`)

```
docs/iaynu/dev-a-rules.md의 규칙을 따른다. server/schemas.py는 읽기만 하고 고치지 마.

Python FastAPI로 M6 서버 뼈대를 만들어 줘.
1. server/pyproject.toml (fastapi, uvicorn, pydantic v2, pytest, httpx). Python 3.9에서도 동작할 것
2. server/app/main.py: 개정안 4-4의 REST API 전체를 schemas.py의 요청·응답 모델로 선언.
   지금은 stub 응답(fixtures의 고정 데이터)을 돌려준다
   - 모든 응답 헤더에 contract_version (schemas.CONTRACT_VERSION)
   - 오류는 schemas.ErrorResponse 형식으로만
3. WS 엔드포인트 /v1/ws: schemas.WsEvent 형식, seq 증가, fixtures/ws/*.jsonl 녹화 이벤트를 재생하는 모드
4. server/stubs/: M2 understand/render, M3 analyze, M4 recommend/check/similar/should_suggest,
   M5 plan/route/replan/clock.now, M7 providers.search_places/route_matrix/weather/preloaded 를
   docs/iaynu/dev-a-rules.md와 개정안 4-5에 적힌 시그니처 그대로 stub으로. 설정값(STUB_MODE)으로 진짜/stub 전환
5. 모든 API 호출마다 MetricEvent를 메모리 저장소에 기록
6. server/scripts/export_contracts.py: schemas.py → contracts/openapi.json, contracts/types.ts, contracts/events.ts 생성
7. tests/: 모든 엔드포인트가 스키마에 맞는 응답과 contract_version 헤더를 주는지 확인하는 계약 테스트

끝나면 실행 명령어를 docs/iaynu/dev-a-rules.md의 "명령어" 섹션에 실제 값으로 갱신하고, 만든 파일 목록과 테스트 결과를 보고해 줘.
```

---

## ③ Sonnet — JS 브리지 계약 + 브라우저용 가짜 브리지 (워크트리 `wt-voice`)

```
docs/iaynu/dev-a-rules.md를 따른다. M1 JS 브리지의 계약을 만들어 줘(Android 구현은 아직 하지 않는다).

1. contracts/bridge.d.ts
   - 함수 5개: startListening(), stopListening(), speak(text, turn_id), cancelSpeech(), pickVideo()
   - 이벤트 7개: mate:wake, stt_partial, stt_final, speech_start, tts_done, tts_stopped, error
   - 모든 이벤트에 t_device(ms). stt_final은 t_speech_end, speech_start는 t_speech_start,
     tts_stopped는 t_stopped 포함. server/schemas.py의 BridgeEvent와 필드를 일치시킬 것
2. contracts/fake-bridge.js: 브라우저에서 텍스트 입력을 음성처럼 다루는 가짜 브리지.
   speak()는 글자 수 기준으로 재생 시간을 흉내 내고, 재생 중 입력이 오면
   K-03 순서대로 tts_stopped → speech_start → stt_final 을 발생시킨다
3. 사용 예시와 이벤트 순서도를 contracts/BRIDGE.md에 정리 (UI-1이 읽는다)
```

---

## ④ Opus — 턴 취소 + 승인 게이트 핵심 로직 (워크트리 `wt-core`, ② 이후)

```
docs/iaynu/dev-a-rules.md의 "절대 규칙" 7·8번과 "승인 규칙"을 구현해 줘. stub이 아닌 진짜 로직이다.

1. 턴 관리: POST /v1/turns, POST /v1/turns/{id}/cancel
   - supersedes가 있는 새 턴이 오면 이전 턴을 cancelled로 표시
   - cancelled 턴에 늦게 도착한 결과는 버리고 TURN_CANCELLED로 기록, 상태를 바꾸지 않는다
   - turn.state WS 이벤트 발행
2. 버전·멱등: 조건 원장, 후보 목록(list_version), 일정 버전에 base_version 검사
   - 다르면 STALE_VERSION + current_version
   - 같은 request_id / proposal_id 재요청은 1회만 처리하고 같은 결과를 반환
3. 승인 게이트: POST /v1/itineraries/{id}/approve, POST /v1/proposals/{id}/decision
   - 음성·터치 같은 경로. 변경안 ID·기반 버전·condition_version을 확인. moving은 보지 않는다
   - open이 아닌 변경안은 PROPOSAL_NOT_OPEN
   - 승인 직전 새 요청으로 기반 버전이 바뀐 경우 승인 거부(R-15)
4. 테스트: 요청 순서를 뒤섞는 동시성 테스트, 늦은 응답 테스트, 같은 승인 2번 테스트,
   승인과 새 변경 요청이 거의 동시에 오는 테스트

저장소는 지금은 메모리(인터페이스로 분리해서 나중에 DB로 바꿀 수 있게). 설계 판단이 필요한 곳은 코드 주석이 아니라 보고에 적어 줘.
```

---

## ⑤ Haiku — 발화 골든셋 초안 + 팀 공지문

```
1. fixtures/utterances/golden_v0.json 초안을 만들어 줘.
   형식: [{"text": "...", "expected": {"type": "<IntentType 값>", "slots": {...}}, "note": "..."}]
   IntentType 값은 server/schemas.py의 IntentType을 그대로 쓴다.
   의도마다 자연스러운 한국어 운전 중 말투 5개씩. 특히 아래를 꼭 포함:
   - 정정: "아니, 카페 말고 전시로", "여섯 시 말고 여섯 시 반까지"
   - 여유: "여유 없어도 돼"
   - 목적지: "양평 가는 길에", 모호한 목적지("거기 가자")
   - 승인/거절/보류: "응 그렇게 해", "아니 됐어", "잠깐만 생각해 볼게"
   - "추천 그만", "아까 코스로"
   슬롯 값에 시각·분을 계산해 넣지 말고, 말한 그대로의 표현만 넣어 줘.

2. 팀 공지문(카톡용, 10줄 이내):
   오늘 공유하는 것(schemas.py v1, openapi.json, types.ts, bridge.d.ts, 가짜 브리지, stub 서버),
   각자 받아 쓰는 방법, 스키마 변경은 PR + A 승인이라는 규칙, 0일차 확정 질문 목록 링크.
```

→ **골든셋은 A가 직접 훑어보고 확정한다.** 정답 라벨이 틀리면 이후 모든 M2 평가가 틀어진다.

---

## ⑥ Fable — 팀 공유 전 최종 검토 (저녁)

```
오늘 만든 것(server/, contracts/, fixtures/)을 팀에 공유하기 전에 검토해 줘.
1. contracts/의 자동 생성물이 schemas.py와 일치하는지
2. stub 시그니처가 개정안 4-5 모듈 표와 일치하는지 (B, C가 이걸 보고 일을 시작한다)
3. ④ 승인 게이트·턴 취소 로직에 레이스 조건이 남아 있는지
4. docs/iaynu/dev-a-rules.md 규칙 위반(숫자 생성, 상태 보관, datetime.now() 직접 사용 등)
결과를 "공유 전 반드시 수정 / 내일 해도 됨" 두 묶음으로.
```

---

## 오늘 끝났다고 볼 기준

- [ ] `schemas.py` v1 확정, `contracts/`에 openapi.json·types.ts·events.ts·bridge.d.ts
- [ ] stub 서버가 뜨고 모든 API가 스키마에 맞는 응답 + contract_version 헤더
- [ ] 가짜 브리지로 끼어들기 순서(K-03) 재현
- [ ] 턴 취소·승인 게이트 테스트 통과
- [ ] 팀 공지 발송 → 내일부터 S1·S2 음성 실험 시작
