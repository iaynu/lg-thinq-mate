# 계약 v1.1 — 서버 뼈대 작업자가 알아야 할 것

`server/schemas.py`의 `CONTRACT_VERSION = "1.1.0-draft"` 기준. 근거와 API별 모델 표는 `schema-v1.1-recommendation.md`(1·2·5절).

## 합집합 타입

- `WsEvent`와 `BridgeEvent`는 클래스가 아니라 합집합 타입이다.
- 만들 때는 개별 클래스(`TurnStateEvent(...)`, `SttFinalEvent(...)`)를 쓴다.
- 검증할 때는 `TypeAdapter(WsEvent)`, `TypeAdapter(BridgeEvent)`를 쓴다.
- WS 모델은 REST 모델을 참조하므로 `schemas.py` 파일 끝(`__all__` 앞)에 둔다.

## events.ts는 따로 생성

- WS 이벤트는 REST 엔드포인트가 참조하지 않아 FastAPI의 `openapi.json`에 들어가지 않는다.
- `events.ts`는 `TypeAdapter(WsEvent).json_schema()`에서 따로 만든다.
- `scripts/export_contracts.py`는 합집합(`oneOf` 9개)을 `export type WsEvent = ... | ...`로 만들고, 각 이벤트의 `type`이 리터럴이라 TS에서 좁혀진다.
- 기본값이 있는 필드(`contract_version`, `shortage` 등)는 TS에서 선택(`?`)으로 나온다.

## stub의 임시 타입

- `schemas.py`에 없는 타입(`Geometry`, `ProposalDraft`, `Point`)은 `server/stubs/types.py`에 임시로 뒀다.
- `area`, `state`, `stops`, M7 반환 dict의 모양과 M3·M4·M5 진짜 모듈의 경로(`video`, `recommend`, `planner`)도 임시다. 개발 B·C가 확정한다.

## 턴 응답

- `POST /v1/turns`는 202 + `Turn`만 돌려주고 결과는 WS `turn.state`로 보낸다. `eval/text-turn`만 동기(`TurnResult`).
- 접수 단계에서 알 수 있는 오류(검증 실패, 취소된 ID, `REQUEST_ID_REUSED`)는 202 대신 `ErrorResponse`로 바로 돌려준다.

## 오류 코드와 HTTP 상태 (권장, 뼈대에서 확정)

| HTTP | `ErrorCode` |
|---|---|
| 404 | `NOT_FOUND` |
| 409 | `STALE_VERSION`, `TURN_CANCELLED`, `PROPOSAL_NOT_OPEN`, `REQUEST_ID_REUSED`, `AMBIGUOUS_TARGET`, `INVALID_STATE` |
| 422 | `VALIDATION_ERROR` |
| 429 | `PROVIDER_RATE_LIMITED` |
| 500 | `JOB_FAILED`, `INTERNAL` |
| 503 | `PROVIDER_UNAVAILABLE` |

`INSUFFICIENT_CANDIDATES`는 권장안에 대응 상태가 없다. 뼈대에서 정한다.

## v1.2.0-draft 변경 (계약 정리)

- `tts_done`·`tts_stopped`의 `turn_id`가 필수다(bridge.d.ts와 같음). 다른 브리지 이벤트는 선택 그대로.
- 화면 규칙을 `#` 주석에서 `Field(description=...)`·독스트링으로 옮겨 `types.ts`·`events.ts`에 나온다(`TurnStateData`의 `reply`·`error`, `seq`, 낮은 version 버림 등).
- `fastapi==0.128.1`, `pydantic==2.12.5`로 고정.
- `fixtures/ws/demo02.jsonl`은 실제 서버 순서(`itinerary.updated` → `proposal.resolved`)다.

## v1.3.0-draft 변경 (M2 계약 3건)

계약 변경이다. `CONTRACT_VERSION`은 `1.3.0-draft`.

- `Intent.source: "rule" | "llm" | "fallback"` 추가. 기본값 `"llm"`이라 이 필드가 없는 기존 값·fixture도 그대로 검증되고, 생성 타입에서는 선택(`source?`)이다. 의도를 만든 방식을 지표·디버깅에 쓰려는 값이다. stub m2는 `"rule"`을 돌려준다(`fixtures/api/stub_data.json`).
- `PendingQuestion.proposal_id: Optional[ID] = None` 추가. `kind`가 `approve_proposal`일 때 "응"이 어느 변경안에 대한 답인지 가리킨다. 기존 클라이언트는 그대로 동작한다.
- `UnderstandContext.open_proposal_ids: List[ID]`를 `open_proposals: List[ProposalSummary]`로 바꿨다. `ProposalSummary`는 `id`, `trigger`, `reason`이다(`trigger`는 `ChangeProposal.trigger`와 같은 `ProposalTrigger`). **이름이 바뀌어 호환이 깨진다.** 모델이 `extra="forbid"`라 옛 `open_proposal_ids`를 보내면 거부된다. 저장소 안에서 이 필드를 쓰는 곳은 없었다(core·approval·테스트 모두). `UnderstandContext`는 REST·WS에 나오지 않아 `contracts/`에는 나타나지 않는다.
- `contracts/`는 `python -m scripts.export_contracts`로 다시 만들었다(fastapi 0.128.1, pydantic 2.12.5). `Intent.source`는 `types.ts`, `PendingQuestion.proposal_id`는 `types.ts`·`events.ts`에 반영된다.
- 하지 않은 것: `tts_started` 브리지 이벤트(제외), `core.py` 파이프라인 구조 변경.
