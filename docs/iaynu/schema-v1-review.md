# schemas.py v1 초안 검토

- 검토 대상: `server/schemas.py` (`CONTRACT_VERSION = "1.0.0-draft"`), `CLAUDE.md`
- 기준 문서: 「길목 → Travel 모드 개정안 · 검증 · 레드팀 검토」. 파일 이름은 v0.1이지만 본문 제목은 v0.3이고(12-4 첫 항목), 본문 v0.3을 기준으로 봤다.
- 읽은 범위: 3-1, 3-2, 4-1~4-5, 5장, 6장, 7장, 10~13장
- `schemas.py`는 고치지 않았다. 아래 "확인함"은 Python 3.9.2 + Pydantic 2.12.5에서 모듈을 읽어 직접 돌려 본 결과다(`python -B`, 파일 생성 없음).
- 번호: 필-n(반드시 수정), 권-n(권장), 질-n(0일차 질문). 문서의 레드팀 번호 R-n과 섞이지 않게 했다.

## 결론

1. **옮겨 적기는 정확하다.** 4-3의 인터페이스 9개와 `CheckState`, v0.3 추가 항목 5개, WS 이벤트 9개, 브리지 함수 5개·이벤트 7개는 빠짐없이 들어 있다. 다르게 옮긴 곳은 `Candidate.origin` 이름 하나다(TBD-1).
2. **4-4 API 표는 절반만 옮겨졌다.** 요청 모델이 없는 API가 7종, 응답 모델이 없는 API가 대부분이다. 이대로 `openapi.json`을 만들면 UI-2의 목 서버가 돌려줄 응답 모양이 없다(필-6).
3. **승인·멱등·STALE_VERSION은 "일정 버전" 한 축으로는 구현할 수 있다. R-15는 스키마 수준에서 막히지 않는 경로가 남아 있다.** 큰 것 네 가지는 조건이 바뀐 뒤 옛 조건으로 계산한 변경안이 승인되는 경로(필-1), 사용자가 들은 변경안과 다른 변경안이 "응"으로 승인되는 경로(필-3), 처리 중인 턴을 취소할 ID가 없는 경로(필-4), 늦은 WS 이벤트가 최신 화면을 덮는 경로(필-5)다. 전체 11개 경로의 판정은 부록 A에 있다.
4. 반드시 수정 9건은 대부분 필드 추가라 A가 반나절 안에 반영할 수 있다. 그중 필-2·필-5·필-6은 C와 UI의 답(질-C, 질-UI)이 있어야 모양이 확정된다.

---

## 1. 반드시 수정

### 필-1. 추천·일정·변경안에 "어느 조건 원장 버전으로 계산했는지"가 없다

- 현재: `Candidate`는 `list_version`만, `Itinerary`·`ChangeProposal`·`RecommendResponse`는 조건 원장 버전을 갖지 않는다.
- 깨지는 경로: 변경안 P1(일정 v1 기반, 귀가 18:00으로 검사)이 열려 있다 → 사용자가 "여섯 시 말고 다섯 시까지"로 조건을 바꾼다(원장 v3→v4, 일정 버전은 그대로 v1) → P1 승인이 도착한다 → 게이트는 변경안 ID와 일정 기반 버전만 보므로 통과한다 → 새 귀가 조건을 어기는 일정이 위반 표시 없이 확정된다.
- 수정: `condition_version: int`를 `RecommendResponse`, `Itinerary`, `ChangeProposal`에 추가한다. 게이트 통과 조건을 "변경안 open + 일정 기반 버전 일치 + 조건 원장 버전 일치"로 문서화한다. 조건이 바뀌면 열린 변경안을 `stale`로 돌리는 방식도 같은 효과지만, 그때도 이 필드가 있어야 판별할 수 있다.
- 근거: 5장 1번(추천·코스·재계획·지표가 같은 조건 사본 버전을 참조), 4-2 셋째 규칙(기반 버전), 6장 R-15, 3-1 10:02 장면(정정 후 귀가 조건 유지).

### 필-2. `ChangeProposal`만으로는 승인 결과를 만들 수 없다

- 현재: `id, base_version, trigger, reason, diff: Any, violations, status`. 어느 일정의 버전인지, 어느 요청이 만들었는지, 승인하면 어떤 일정이 되는지가 없다.
- 문제 세 가지
  1. `base_version`이 가리키는 대상(일정 ID, 여행 ID)이 없다. 게이트가 "현재 버전"을 어디서 읽을지 스키마로 알 수 없다.
  2. 만든 요청(`request_id` 또는 턴 ID)이 없다. 취소된 턴이 만든 변경안을 `cancelled`로 돌릴 연결 고리가 없다(4-2 넷째 규칙).
  3. 승인 뒤 상태가 없다. M6는 경로·ETA를 계산하지 않으므로(4-5 M6 "하지 않는 것") 승인 시점에 M5를 다시 부르게 되고, 그러면 사용자가 승인한 숫자와 확정된 숫자가 달라질 수 있다.
- 수정: `itinerary_id`, `trip_id`, `created_by_request_id`, `condition_version`(필-1), `proposed: Itinerary`(M5가 만든 완성본, `status="draft"`)를 추가한다. `diff`는 화면 표시용으로만 둔다(TBD-3). M5의 `replan()` 반환형 `ProposalDraft`도 모델로 추가한다(질-C3).
- 근거: 4-3 ChangeProposal, 4-5 M5 행(`replan → ProposalDraft`), 4-5 통합 규칙 4번(숫자는 M4·M5만), 3-2 단계 2 완료 판정(승인 전 확정본 불변), R-15.

### 필-3. 음성 승인과 번호 선택이 "사용자가 보고 들은 것"에 묶이지 않는다

- 현재: `TurnCreate`에는 `session_id, request_id, supersedes, input_mode, text, t_utterance_end`뿐이다. 서버는 턴을 처리하는 시점의 상태로 승인 대상을 찾는다.
- 깨지는 경로 1(승인): P1을 읽어 주는 중 사용자가 "응" → 그 사이 비 예보 감지로 P1이 `stale`, P2가 열림 → 턴 처리 시점에 "열린 변경안이 정확히 1개"가 성립 → 사용자가 듣지 않은 P2가 승인된다.
- 깨지는 경로 2(번호): 조건 정정으로 후보 목록이 다시 만들어지는 중 "두 번째로 코스 짜줘" → 새 목록의 2번이 선택된다.
- 깨지는 경로 3(TTS 중 승인): `UnderstandContext.tts_active`는 있는데 채울 값이 없다. TTS 재생 여부는 단말만 알고, `TurnCreate`에 그 정보가 없다.
- 수정: `TurnCreate`에 클라이언트가 본 상태를 싣는다. `observed: {proposal_id?, itinerary_version?, list_version?, condition_version?}`와 `barge_in: bool`(발화 시작 때 TTS가 재생 중이었는지). 서버는 승인 의도일 때 `observed.proposal_id`가 유일하게 열린 변경안과 같을 때만 게이트로 넘기고, 다르면 되묻는다. `barge_in`이 참인 승인 발화는 재확인으로 보낸다.
- 근거: 5장 7번(열린 변경안 1개 + 승인 의도 + 확신도, 스피커 출력 배제), R-02 대응("변경안 ID 바인딩", TTS 중 승인은 중단 후 재확인), R-15 앞 절, 12-4 넷째 항목.

### 필-4. 턴 ID를 누가 만드는지 정해지지 않아 처리 중인 턴을 취소할 수 없다

- 현재: `Turn`에는 `id`와 `request_id`가 둘 다 있고 `TurnCreate`에는 `id`가 없다. 서버가 ID를 만든다는 뜻으로 읽힌다.
- 문제: K-03 ③은 UI가 `POST /v1/turns/{id}/cancel`을 보내는 단계다. 취소 대상이 아직 응답을 받지 못한 턴이면 UI는 그 ID를 모른다. `supersedes`에 넣을 값도 없다.
- 수정: 턴 ID는 클라이언트가 만든다(`TurnCreate.id`, UUID). `request_id`와 하나로 합치는 편이 단순하다. 취소 요청 본문 `TurnCancel {reason: "barge_in" | "new_request" | "user", t_speech_start?}`을 추가한다. 서버는 모르는 ID의 취소도 기록해 두었다가 뒤늦게 도착한 생성 요청을 `TURN_CANCELLED`로 거절한다(순서가 뒤바뀐 도착 대비).
- 근거: 4-5 v0.3 추가 규칙 K-03, 12-2 K-03, 4-2 넷째 규칙, 4-4(`POST /v1/turns/{id}/cancel`).

### 필-5. `WsEvent.data`가 `Dict[str, Any]`라서 events.ts가 비어 나온다

- 확인함: JSON 스키마가 `{"additionalProperties": true, "type": "object"}`로 나온다. 자동 생성한 `events.ts`에는 이벤트별 필드가 없다.
- 문제 두 가지: UI ↔ M6 경계의 계약 산출물이 사실상 없다. 그리고 이벤트에 버전이 들어간다는 보장이 없어서 UI가 늦게 온 `itinerary.updated`를 버릴 기준이 없다(R-15 뒷절 "늦은 경로 응답이 최신 지도를 덮음").
- 수정: 이벤트별 데이터 모델을 만들고 `type`으로 구분하는 합집합(discriminated union)으로 바꾼다. 최소 필드 제안:

| 이벤트 | 데이터 |
|---|---|
| `turn.state` | `turn_id, state, reply?`(응답 문장 전달 방식은 질-A1) |
| `content.job` | `content_id, job: JobState` |
| `candidates.ready` | `trip_id, list_version, condition_version, request_id` |
| `itinerary.updated` | `itinerary: Itinerary`(버전 포함) |
| `proposal.open` | `proposal: ChangeProposal` |
| `proposal.resolved` | `proposal_id, status, itinerary_version?, input_mode?` |
| `condition.updated` | `trip_id, version, changed_keys` |
| `situation.detected` | `kind, simulated, basis_time, affected_place_ids`(질-C6) |
| `vehicle.state` | `VehicleState` |

- 규칙 한 줄을 스키마 주석에 넣는다: "클라이언트는 자신이 가진 것보다 낮은 버전의 이벤트·응답을 버린다."
- 근거: 4-5 경계별 통합 계약 UI ↔ M6 행(`events.ts` 자동 생성), 4-4 WS 이벤트 목록, R-15.

### 필-6. 4-4 표의 요청·응답 모델이 빠져 있다

요청 모델이 없는 API

| API | 필요한 것 | 근거 |
|---|---|---|
| `POST /v1/places/{id}/confirm` | 확인·거절, 동명 장소 중 고른 `place_id` | 4-4, 3-1 금 21:30 장면 |
| `POST /v1/trips/{id}/revert` | `request_id`, 기반 버전, 복귀 대상 | 4-4, 3-1 장면 E |
| `POST /v1/turns/{id}/cancel` | 필-4의 `TurnCancel` | 4-4, K-03 |
| `POST /v1/trips/{id}/end` | `request_id`, 평가(건너뛰기 가능) | 4-4, 3-1 17:30 장면 |
| `/v1/memory` 생성·수정·삭제 | `kind, content`, 저장 범위 확인 여부 | 4-4, 3-1 17:30 장면 |
| `POST /v1/contents` | multipart 필드 이름, 크기·형식 제한 | 4-4, 12-1 V-01 |
| `GET /v1/metrics/...` | 경로와 조회 조건 | 4-4, 12-3 C-5 |

응답 모델이 없는 API: `RecommendResponse`와 `ConditionLedger`를 뺀 전부다. 그중 없으면 구현이 막히는 것:

- **`Trip`** 모델 자체가 없다(`id, session_id, status, condition_version, started_at, ended_at`). `POST /v1/trips`의 응답이다.
- **`POST /v1/turns`의 응답**이 없다. 음성 흐름의 중심 API인데 응답 문장(템플릿 ID·값), 만들어진 후보 목록·변경안 참조를 어디로 돌려주는지 정해지지 않았다(질-A1).
- **`POST /v1/itineraries`의 응답**이 없다. 4-4는 승인을 "`base_version`, `proposal_id`로 멱등"이라 적었으므로 초안 생성이 `proposal_id`를 돌려줘야 한다. 초안 승인도 변경안 하나로 다루면(`trigger="user"`, 확정본이 없을 때 `base_version=0`) 게이트가 한 경로가 된다.
- **승인·결정의 응답**이 없다. "같은 요청은 같은 결과를 돌려준다"를 지키려면 결과 모양이 고정돼야 한다. 제안: `DecisionResult {proposal: ChangeProposal, itinerary?: Itinerary, replayed: bool}`.
- **`ItineraryApprove`에 `input_mode`가 없다.** `MetricEvent.input_mode`가 필수라 승인 이벤트를 기록할 수 없고, 주행 중 터치 승인 비율(13-1 D-6 (4))도 낼 수 없다. `ProposalDecision`에는 있다.
- 찜 목록 조회(`GET /v1/places`)가 4-4에 없다. 4-4는 "길목 대비 변경분" 표라 길목 API를 이어받는 것으로 보이지만 확인이 필요하다(질-B5).

근거: 4-4 표 전체, 4-5 경계별 통합 계약(OpenAPI 기반 목 서버), 4-2 셋째 규칙.

### 필-7. `ConditionPatch`가 서버가 정할 값을 클라이언트에 요구한다

- 확인함: `conditions: List[TripCondition]`이라 `updated_at`과 `version` 없이 보내면 검증 오류가 난다.
- 문제: 두 값은 M6가 `clock.now()`와 원장 버전으로 채워야 한다. 클라이언트가 시각을 만들면 통합 규칙 5번(시각은 `clock.now()`만)에 어긋난다. 조건을 지우는 표현도 없다.
- 수정: 입력용 `TripConditionInput {key, value, scope, source, stated_unlimited?, margin_min?}`을 따로 두고, `ConditionPatch {request_id, base_version, set: List[TripConditionInput], remove: List[ConditionKey]}`로 바꾼다. 응답은 `ConditionLedger`.
- 근거: 4-3 TripCondition, 4-5 M2 행(정정에서 바뀐 조건만 추출), 4-5 통합 규칙 5번.

### 필-8. 멱등 규칙이 스키마 안에서 서로 어긋난다

1. `PROPOSAL_NOT_OPEN` 주석이 "이미 처리됐거나"인데, 통합 규칙은 "같은 `proposal_id`는 1회만 처리하고 같은 결과"다. 음성 "좋아"와 터치가 거의 동시에 오면(서로 다른 `request_id`) 하나는 오류가 된다. 다음처럼 정한다.

| 상황 | 결과 |
|---|---|
| 같은 `request_id` 재전송 | 저장해 둔 처음 응답 그대로(`replayed=true`). 버전 검사보다 먼저 확인한다 |
| 다른 `request_id`, 이미 같은 결정으로 처리된 변경안 | 성공, 같은 결과(`replayed=true`) |
| 다른 `request_id`, 반대 결정(승인된 것을 거절) | `PROPOSAL_NOT_OPEN` |
| `stale`·`cancelled` 변경안 | `PROPOSAL_NOT_OPEN` |
| 같은 `request_id`인데 본문이 다름 | 새 오류 코드(권-6) |

   첫 줄의 순서가 중요하다. 버전 검사를 먼저 하면 성공한 승인의 재전송이 `STALE_VERSION`으로 바뀐다.
2. `DemoInject`에 `request_id`가 없다. 조작판 두 번 탭이나 재전송으로 같은 상황이 두 번 들어가면 변경안이 2개 열리고, 음성 승인이 `AMBIGUOUS_TARGET`으로 막힌다.
3. `DeviceLogBatch`에 묶음 ID가 없다. 재전송하면 호출어 오활성 횟수가 두 번 세어진다.

근거: 4-2 셋째 규칙, 4-4(`proposal_id`로 멱등), 5장 5번(같은 이벤트 1회), 12-1 V-04.

### 필-9. 대화 의도가 시나리오 발화를 다 받지 못하고, "응"이 승인으로 잘못 묶일 수 있다

- 빠진 의도

| 발화 | 필요한 의도 | 근거 |
|---|---|---|
| "거긴 너무 멀어, 비슷한 곳 없을까" | `find_similar` | 3-1 장면 B, 5장 3번 |
| "좀 쉬었다 가고 싶어" | `request_rest` | 3-1 장면 D, 5장 4번(휴식 트리거는 발화뿐) |
| "그거 잊어줘" | `forget` | R-17, 4-5 M2 행(기억) |

- `UnderstandContext`에 "방금 시스템이 무엇을 물었는지"가 없다. M2 응답 규칙은 상위 2개를 말한 뒤 "나머지 3개 더 들을까요?"를 묻는다(12-1 V-05). 사용자가 "응"이라고 답하면 M2는 `approve`로 볼 수밖에 없고, 그때 열린 변경안이 1개면 승인 조건이 성립한다. 유지할 요소 확인(장면 B), 목적지 후보 되묻기(13-5), 기억 저장 범위 확인(3-1 17:30)도 같은 구조다.
- 수정: `UnderstandContext.pending_question: {question_id, kind, options?}`을 추가하고, "긍정 답은 직전 질문에 묶는다. 직전 질문이 변경안 승인 요청일 때만 `approve`가 된다"를 규칙으로 적는다.
- 근거: 12-1 V-05, 5장 7번, R-02.

---

## 2. 권장

### TBD(0일차) 4건의 추천값

| # | 위치 | 추천값 | 이유 |
|---|---|---|---|
| TBD-1 | `Candidate.origin`의 `destination_area` | **`destination_search`** | 13-5 설계 초안이 이미 이 이름을 쓴다. 세 번째 이름을 만들면 문서·코드·지표가 따로 논다. 목적지 반경과 경로 주변은 화면 표시가 "목적지 주변 AI 추천" 하나이므로 값도 하나로 둔다 |
| TBD-2 | `Candidate.origin`의 `preloaded` | **`origin`에서 빼고 `Candidate.saved_source?: "video_analysis" \| "preloaded"`로 분리** | `origin`은 "왜 추천됐나", 사전 적재는 "찜이 어디서 왔나"로 축이 다르다. 한 필드에 넣으면 "사전 적재 찜을 그대로 추천"과 "사전 적재 찜과 비슷한 곳"을 구분할 수 없다. 13-4는 "개발 C: 변경 없음"이라 했으므로 M4가 이 값을 알 필요가 없고, M6가 `ExtractedPlace.source`를 옮겨 적으면 된다. 13-5의 근거별 수락률(찜 / 목적지 주변 / 사전 적재)은 두 필드 조합으로 낼 수 있다 |
| TBD-3 | `ChangeProposal.diff: Any` | **`proposed: Itinerary` + `diff: ItineraryDiff`** | 아래 구조 제안 참고. 전후 숫자를 UI가 빼서 만들면 통합 규칙 4번에 어긋난다 |
| TBD-4 | `IntentType.MORE_DETAILS` | **유지하되 `more_candidates`로 이름 변경** | V-05의 뜻은 "나머지 후보 듣기"다. `more_details`는 "이 후보 자세히"와 헷갈린다. "왜?" 같은 이유 질문은 13-1 D-6이 S1 뒤에 정한다고 했으므로 지금 넣지 않는다 |

`origin`의 나머지 값은 4-3 이름(`saved_exact`, `preference`, `similar_to`)을 유지한다. 13-5의 `wishlist`는 `saved_exact`와 같은 뜻이므로 문서 쪽 표기를 맞추도록 알린다.

`ItineraryDiff` 구조 제안(C와 UI-2 확정 필요, 질-C3):

```python
class StopChange(Contract):
    op: Literal["add", "remove", "replace", "move", "retime"]
    before: Optional[Stop] = None   # add면 없음
    after: Optional[Stop] = None    # remove면 없음

class ItineraryDiff(Contract):
    stops: List[StopChange]
    return_eta_before: datetime
    return_eta_after: datetime
    return_margin_before_min: int   # M5가 계산
    return_margin_after_min: int
```

같은 상황에서 변경안이 2개 나오는 경우(3-1 장면 C: 순서 변경안과 전시 제외안)를 위해 `ChangeProposal`에 `group_id`와 `option_no`를 둔다. 하나를 승인하면 같은 묶음의 나머지는 `stale`이 된다.

### TBD 표시가 없지만 문서에 근거가 없는 값

머리말은 "문서에 근거가 없어 A가 임시로 정한 값"에 TBD를 붙인다고 했다. 아래도 같은 성격이니 TBD로 표시하고 회의에서 확인하길 권한다.

- `ErrorCode`: 문서에 이름이 나오는 것은 `STALE_VERSION`뿐이다. 나머지 10개
- `TurnState`의 `done`, `failed`(4-4는 듣는 중·처리 중·말하는 중·취소 4개)
- `KNOWN_CONDITION_KEYS`의 `destination`(13-5는 목적지를 "슬롯"이라고만 했다)
- `IntentType`의 `start_travel`, `recommend`, `stop_suggestions`, `unknown`
- `ConditionLedger.version`, `WsEvent.seq`, `ErrorResponse.retryable`
- `Turn`, `UnderstandContext`, `Intent.needs_clarification`·`clarify_question_id`

### 권-1. 시각 타입을 고정한다

- 확인함: 시간대 없는 `datetime`이 그대로 통과한다. 가상 시각과 실제 조회 시각이 함께 다니는 계약이라(R-10) 시간대 없는 값이 섞이면 원인을 찾기 어렵다. 모든 `datetime`을 Pydantic `AwareDatetime`으로 바꾼다.
- `BridgeEvent.t_*`는 `int`(ms), `TurnCreate.t_utterance_end`와 `MetricEvent.t_*`는 `datetime`이다. 응답 지연은 단말 시각끼리만 빼야 맞으므로(12-1 V-02) `t_device`를 "단말 Unix epoch ms"로 정의하고, 지표의 `t_utterance_end`·`t_first_response`도 같은 단위의 단말 시각으로 맞춘다. 서버 시각은 이름을 달리한다(`t_server_result`).
- 근거: 4-2 첫째 규칙, R-10, 12-1 V-02, 13-1 D-2.

### 권-2. 버전 세 가지에 이름을 붙인다

- 조건 원장 버전, 후보 목록 버전, 일정 버전이 모두 `base_version`·`version`으로 불린다. 요청 필드를 `condition_version` / `list_version` / `itinerary_version`으로 풀어 쓴다.
- `ErrorResponse.current_version`만으로는 어느 버전이 낡았는지 알 수 없다. `stale_resource: "conditions" | "candidates" | "itinerary"`를 추가한다.
- `TripCondition.version`의 뜻을 정한다. 제안: "이 조건이 마지막으로 바뀐 원장 버전". 바뀐 조건만 가려낼 수 있다.
- 근거: 4-2 셋째 규칙, 4-3.

### 권-3. `Itinerary`의 ID·버전 의미와 귀가 여유 숫자

- `id`가 버전마다 새로 생기는지, 여행당 하나이고 `version`만 오르는지 적는다. 제안: 여행당 `id` 하나, 확정할 때마다 `version` +1, 각 버전 레코드는 불변, 이전 버전은 `superseded`.
- `trip_id`, `condition_version`(필-1), `planned_departure`(4-5 M5 행의 ETA 규칙)를 추가한다.
- C-2는 "귀가 여유 부족 표시와 남는 분 안내"를 요구한다. 지금은 `flags: ["margin_short"]`만 있고 남는 분 숫자가 없다. UI가 `return_by − return_eta`를 계산하면 통합 규칙 4번에 어긋난다. `Itinerary.return_margin_min: int`를 M5가 채운다.
- 근거: 4-3, 11장 C-2, 4-5 통합 규칙 4번, 4-5 UI-1 행(귀가 여유 표시).

### 권-4. 턴 상태를 서버 것과 단말 것으로 나눈다

- `listening`과 `speaking`은 단말만 아는 상태다. M1은 서버를 부르지 않고(4-5 M1 "하지 않는 것"), UI가 TTS 시작·종료를 서버에 알리는 API도 없다. 서버 턴 상태를 `processing / responded / cancelled / failed`로 줄이고 듣는 중·말하는 중은 UI가 브리지 이벤트로 만들거나, UI가 `tts_done`을 보고하는 API를 추가한다(질-UI1-2).
- "취소"가 두 가지다. 처리 중 취소(결과를 버림)와 말하는 중 끼어들기(결과는 이미 반영됐고 음성만 멈춤, 3-1 10:02). 후자를 `interrupted`로 따로 두거나 `effects_committed: bool`을 붙인다. "늦은 결과를 버린다"는 전자에만 적용된다.
- 세션당 진행 중인 턴은 1개로 서버가 강제한다. `supersedes`가 비어 와도 새 턴이 오면 이전 턴을 취소한다.
- 근거: 4-4 `turn.state`, 4-5 K-03, 4-2 넷째 규칙.

### 권-5. 변경안 상태 전이를 표로 고정한다

- `decision: "hold"`에 대응하는 상태가 없다. 제안: 보류는 `open` 유지, `held_at`만 기록, 재알림은 7장대로 다음 의미 있는 시점 1회.
- `stale`(기반 버전이나 조건 버전이 바뀜, 서버가 자동)과 `cancelled`(만든 턴이 취소됨, 사용자의 새 요청)를 주석으로 구분한다.
- `created_at`, `resolved_at`, `resolved_by: {request_id, input_mode}`를 추가한다. 음성·터치 승인 지표와 사후 확인에 쓴다.
- 근거: 4-3, 4-4(decision 값 재정의), 7장("나중에" 재알림), 13-1 D-6.

### 권-6. 오류 코드 정리

- `INSUFFICIENT_CANDIDATES`를 오류에서 뺀다. R-16의 대응은 "모자라면 실제 수만"이라 5개 미만은 정상 응답이다. `shortage=true`와 실제 개수로 충분하다. 0개도 빈 목록으로 돌려주고 안내 문장은 M2가 만든다(13-5 "주변 장소를 확인하지 못했어요"). 외부 검색 실패는 `PROVIDER_UNAVAILABLE`이다.
- 추가: `INVALID_STATE`(종료된 여행에 승인 등), `REQUEST_ID_REUSED`(필-8), `PAYLOAD_TOO_LARGE`·`UNSUPPORTED_MEDIA`(12-1 V-01).
- `AMBIGUOUS_TARGET`은 음성에서는 오류가 아니라 되묻기 응답이다. REST 오류로 쓰는 경우(터치는 ID를 지정하므로 사실상 없음)를 주석에 적는다.
- 근거: R-16, 13-5, 12-1 V-01, 5장 7번.

### 권-7. 장소 표시 정보와 숫자가 나갈 자리

- `Candidate`와 `Stop`에는 `place_id`뿐이다. 카드에는 이름·이동 시간이, 지도에는 좌표가 필요하다(3-1 10:01). UI는 외부 API를 부를 수 없고 숫자를 만들 수도 없다. 응답에 `place: PlaceSummary {place_id, name, lat, lng, category, data_source, fetched_at}`와 `Candidate.travel_min`을 실어 보낸다. K-02의 "저장 금지"는 저장에 대한 규칙이므로 응답에 실어 전달하는 것과 구분해 적는다(질-B4).
- `taste.reasons: List[str]`, `ChangeProposal.reason: str`, `ConditionCheck.evidence: str`는 자유 문장이라 LLM이 만든 숫자·영업시간이 그대로 나갈 수 있는 자리다. 템플릿 ID + 값으로 바꾸거나, 최소한 "숫자는 넣지 않는다. 엔진 값은 별도 필드로 준다"를 주석과 계약 테스트로 고정한다.
- 근거: 3-1 10:01, 4-5 통합 규칙 4번, K-02, R-16, 13-5(출처와 조회 시각).

### 권-8. `BridgeEvent`를 이벤트별 합집합으로

- 확인함: `BridgeEvent(name="stt_final", t_device=1)`이 `t_speech_end` 없이 통과한다. 지연 측정의 기준 값이 빠져도 계약 위반으로 잡히지 않는다. `name`으로 구분하는 합집합으로 바꾸면 `bridge.d.ts`가 필수 필드를 강제한다.
- `error_code` 값 목록, `mate:wake`의 시작 방식(호출어 / 버튼) 필드를 정한다.
- 근거: 4-3 v0.3 추가 필드, 12-1 V-02·V-04, 4-5 경계별 통합 계약 UI ↔ M1.

### 권-9. 닫을 수 있는 문자열은 닫는다

- 확인함: `TripCondition.key`가 JSON 스키마에서 `string`으로만 나온다. 4-3은 `알려진 값 | string`이다. `Union[Literal[...], str]`로 쓰면 `types.ts`에 알려진 값이 남는다.
- `ConditionCheck.data_source`와 `reason_code`, `MetricEvent.type`은 값 목록을 만든다(질-C2, 질-C7). 화면의 "실제 조회 / 주입값 / 추정값" 배지(3-1 운영 설계)와 "팀 확인값"(5장 9번)이 `data_source`에서 나와야 한다.

### 권-10. 이름과 단위

- `Dwell.min`(최소)과 `margin_min`(분)에서 `min`의 뜻이 다르다. `Dwell {min_minutes, max_minutes}`로 바꾸거나 단위를 주석에 적는다.
- `VehicleState.progress`(0~1인지), `heading`(도, 기준 방향), `Candidate.rank`(1부터), `Taste.score` 범위, `Candidate.similar_to`가 가리키는 대상(후보 ID인지 찜 장소 ID인지)을 적는다.

### 권-11. 그 밖

- 확인함: `__all__`에 모델이 아닌 이름 23개가 들어간다(`Any`, `datetime`, `annotations`, `Field` 등). 계약 자동 생성 스크립트가 `__all__`을 돌면 걸러 내야 한다. 명시적 목록으로 바꾼다.
- `MetricEvent`에 `trip_id`, `turn_id`, 이벤트 자체 시각, `basis_clock`을 추가한다. 집계는 C가 하므로 필요한 키는 C가 정한다(질-C7).
- `WsEvent.seq`: 재연결 때 클라이언트가 마지막 `seq`를 보내는 방법을 정한다. `vehicle.state`는 최신 값만 의미가 있으니 재전송 대상에서 뺀다.
- 응답 헤더 이름 `contract_version`은 밑줄이 있다. 일부 프록시가 밑줄 헤더를 다르게 다루므로 `Contract-Version`을 권한다. 문서(통합 규칙 2번) 표기와 달라지니 팀 확인 후 정한다.
- `SavedContent`에 사전 적재 레코드와 맞출 키(`video_id` 또는 파일 해시)가 없다(질-B2).

---

## 3. 0일차 질문

### 개발 B (M3 영상·찜, M7 장소 데이터)

| # | 확정할 것 | 근거 |
|---|---|---|
| 질-B1 | `ExtractedPlace`: `status`와 `method`가 겹치는 부분 정리, 자동 확정 점수를 필드로 내보낼지, `evidence`가 빈 목록이어도 되는지 | 4-3, 5장 2번 |
| 질-B2 | 사전 적재 레코드 스키마(`video_id`, 장소명, 좌표, 등장 시점, 등록자, 확인 날짜). 새로 올린 파일을 어떤 키로 `video_id`와 맞추는지 | 13-4 "schemas.py에 넣어 모든 모듈이 같은 값을 본다", 4-5 경계별 통합 계약 M7 행 |
| 질-B3 | 미확정 장소 확인 요청 본문: 확인·거절만인지, 동명 후보 목록에서 고르는지. 후보 목록을 `ExtractedPlace`에 실을지 | 4-4, 3-1 금 21:30 장면 |
| 질-B4 | "place_id만 저장" 범위: 이름·좌표를 응답에 실어 전달하는 것은 되는지, 영상에서 뽑은 `ExtractedPlace.name` 저장은 되는지 | K-02, R-11 |
| 질-B5 | 찜 목록 조회 API와 `DELETE /v1/places/{id}`의 의미(완전 삭제인지 표시만인지) | 4-4, 12-1 V-06 |
| 질-B6 | `JobState`: 진행률, 오류 코드 목록, 재시도. 업로드 크기·형식 제한값 | 4-3, 12-1 V-01, 7장 |
| 질-B7 | `providers` 반환형(C가 정하고 B가 구현): 장소 요약, 경로 행렬, 날씨. 실패 시 `PROVIDER_*` 매핑, `data_source` 값(조회값 / 팀 확인값) | 13-6 보완 4, 5장 9번 |

### 개발 C (M4 추천·판정, M5 일정·경로·시뮬레이션)

| # | 확정할 것 | 근거 |
|---|---|---|
| 질-C1 | 조건별 `value` 모양: `return_by` 시각 형식, `max_distance` 단위와 편도·왕복 해석, `destination`을 조건 원장에 넣을지 | 4-3, R-22, 13-5 |
| 질-C2 | `reason_code` 목록, `data_source` 값, 조회 없이 판정한 경우의 `fetched_at` | 4-3, 3-1 운영 설계 |
| 질-C3 | `ProposalDraft` 모델, `ItineraryDiff` 구조(TBD-3), 대안 2개를 묶는 방법 | 4-5 M5 행, 3-1 장면 C |
| 질-C4 | `Candidate`: `origin` 이름(TBD-1·2), `similar_to` 대상, 이동 시간 필드, 같은 점·다른 점 태그 | 4-3, 13-5, 5장 3번 |
| 질-C5 | `Itinerary`: ID·버전 의미, `planned_departure`, 체류 단위, 방문 지점 고유 ID, `visited`를 누가 바꾸는지, `return_margin_min`. 경로 좌표(`Geometry`) 모델과 전달 방법 | 4-3, 4-5 M5 행, 11장 C-2 |
| 질-C6 | `VehicleState` 단위·발행 주기, `situation.detected` 데이터, `DemoInject.params`의 종류별 모양, 배속 제어 | 4-3, 4-4, K-01 |
| 질-C7 | `MetricEvent.type` 목록과 집계에 필요한 `payload` 키, `GET /v1/metrics/...` 응답 모양 | 13-6 보완 1, 12-3 C-5, 13-4, 13-5 |
| 질-C8 | 초기 취향 프로필 스키마와 장소 유형별 체류 기본값 표. `recommend(snapshot, saved, prefs)`의 세 인자 타입, `should_suggest(state)`의 `state` 타입 | 13-1 D-4 "schemas.py에 넣는다", 4-5 M4 행 |
| 질-C9 | 복귀 요청의 대상 지정("아까 코스"가 직전 확정본인지, 버전을 지정하는지) | 4-4, 3-1 장면 E |
| 질-C10 | 조건 변경 시 열린 변경안 처리: 자동 `stale`인지, 승인 때 검사인지(필-1) | 5장 1번, R-15 |

### UI-1 (대화·추천·주행 화면, WS 클라이언트)

| # | 확정할 것 | 근거 |
|---|---|---|
| 질-UI1-1 | 턴 ID를 화면에서 만들 수 있는지(필-4). 세션 ID는 누가 만드는지 | K-03, 3-2 단계 1(두 시작 방식이 같은 세션) |
| 질-UI1-2 | 듣는 중·말하는 중 상태를 화면이 브리지 이벤트로 만들지, 서버에 보고할지(권-4) | 4-5 UI-1 행 |
| 질-UI1-3 | 발화 때 화면에 떠 있던 변경안 ID·후보 목록 버전과 TTS 재생 여부를 요청에 실을 수 있는지(필-3) | 5장 7번, R-02 |
| 질-UI1-4 | 추천 카드에 필요한 필드(이름, 이동 시간, 출처 표시, 귀가 여유 남는 분)를 권-3·권-7 제안으로 충분한지 | 3-1 10:01, 4-5 UI-1 행 |
| 질-UI1-5 | WS 재연결 방식(마지막 `seq` 전달), 낮은 버전 이벤트를 버리는 규칙 구현 위치 | 13-6 보완 7 |
| 질-UI1-6 | 영상 업로드를 화면이 하는지 M1이 하는지. 4-5 M1 행은 "업로드"를 소유하면서 "서버 호출"은 하지 않는다고 적혀 있다 | 4-5 M1 행, 12-1 V-01 |

### UI-2 (콘텐츠·코스·변경·기록·운영 화면, 목 서버)

| # | 확정할 것 | 근거 |
|---|---|---|
| 질-UI2-1 | 변경 전후 비교 화면에 필요한 차이 구조(TBD-3 제안으로 충분한지) | 4-5 UI-2 행, 주차별 작업 2주 |
| 질-UI2-2 | 지도 컴포넌트 입력: 경로 좌표, 목적지와 검색 범위 표시 데이터 | K-04, 13-5 |
| 질-UI2-3 | 시연 조작판 API. 4-4에는 `demo/inject`뿐이고 "사전 적재만 사용" 스위치, 시작 상태 복원, 배속 조절 API가 없다 | 13-4, 3-1 운영 설계, 5장 11번 |
| 질-UI2-4 | 찜 목록 화면 필드("미리 등록된 장소" 표시, 미확정 확인 카드) | 13-4, 4-5 UI-2 행 |
| 질-UI2-5 | 지표 화면의 두 기준 수치와 텍스트 평가 모드 응답 모양 | 12-3 C-5, 12-1 V-03 |
| 질-UI2-6 | 목 서버가 쓸 예시 응답을 누가 만드는지(`fixtures/`), 응답 모델 확정 시점(필-6) | 4-5 경계별 통합 계약 |

### 개발 A가 스스로 정할 것

| # | 정할 것 | 추천 |
|---|---|---|
| 질-A1 | `POST /v1/turns`가 결과를 응답 본문으로 주는지, 접수만 하고 WS로 주는지 | 접수(202) + WS. 상태 변화가 `seq` 한 줄로만 오면 REST 응답과 WS 이벤트의 순서 경합이 없어진다. 텍스트 평가 모드(`eval/text-turn`)만 동기 응답 |
| 질-A2 | 음성 턴과 터치 요청이 겹칠 때의 순서 | 여행 단위로 쓰기를 한 줄로 세우고, 반영 직전에 버전을 다시 검사 |
| 질-A3 | 턴 취소가 되돌리는 범위 | 반영 전 결과만 버린다. 이미 반영된 조건·후보는 유지(권-4) |
| 질-A4 | 초안 승인을 변경안으로 통일할지 | 통일(필-6). 게이트 경로가 하나가 된다 |

---

## 부록 A. R-15 경로별 판정

| 경로 | 현재 스키마 | 막는 수정 |
|---|---|---|
| 승인 재전송(같은 `request_id`) | 구현 가능. 결과 모양만 없음 | 필-6, 필-8 |
| 일정 버전이 바뀐 뒤 옛 변경안 승인 | **막힘**(`base_version` + `STALE_VERSION`) | — |
| 조건이 바뀐 뒤 옛 변경안 승인 | 뚫림 | 필-1 |
| 사용자가 듣지 않은 변경안이 "응"으로 승인 | 뚫림 | 필-3 |
| 되묻기에 대한 "응"이 변경안 승인으로 처리 | 뚫림 | 필-9 |
| 음성과 터치로 같은 변경안 동시 승인 | 한쪽이 오류 | 필-8 |
| 취소된 턴이 만든 변경안이 열린 채 남음 | 뚫림(연결 필드 없음) | 필-2 |
| 처리 중인 턴을 취소(ID를 모름) | 구현 불가 | 필-4 |
| 취소된 턴의 늦은 계산 결과가 서버 상태를 바꿈 | 구현 가능(M6가 반영 직전 턴 상태·버전 재검사). 스키마 추가 불필요 | 질-A2 |
| 늦은 WS 이벤트·REST 응답이 최신 화면·지도를 덮음 | 뚫림(이벤트에 버전 보장 없음) | 필-5 |
| 조작판 중복 주입으로 변경안 2개 | 뚫림 | 필-8 |

R-16(환각)은 `Candidate.place_id` 필수, `shortage`, 판정마다 `data_source`·`fetched_at`으로 구조는 잡혀 있다. 남은 자리는 자유 문장 필드(권-7)와 `INSUFFICIENT_CANDIDATES`의 의미(권-6)다. `place_id`가 실제 검색 결과에서 왔는지는 스키마로 증명할 수 없으므로 M6 계약 테스트로 확인해야 한다.

## 부록 B. 4-3 대조 결과

| 4-3 항목 | 결과 |
|---|---|
| TripCondition + `margin_min` | 일치. `key`의 알려진 값이 타입에서 사라짐(권-9) |
| ConditionCheck + `flags` | 일치 |
| SavedContent, 근거 구간 | 일치 |
| ExtractedPlace | 일치. `source` 추가는 13-4 근거 있음 |
| Candidate | `origin` 값 2개 추가(TBD-1·2), 나머지 일치 |
| Itinerary, 체류 | 일치 |
| ChangeProposal | 일치(문서 자체가 부족, 필-2) |
| MemoryItem, MetricEvent | 일치 |
| VehicleState | 일치 |
| 브리지 `t_device` 등 | 일치(필수 여부가 풀림, 권-8) |
| `Intent.type`의 `set_margin` | 일치 |
| WS 이벤트 8개 + `vehicle.state` | 이름 일치, 데이터 미정(필-5) |
