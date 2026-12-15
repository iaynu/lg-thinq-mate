# 서버 STT 설계 메모 (개발 A, 2026-12-15, Fable 검토 반영)

근거: 주인의 STT 엔진 선정 보고서(OpenAI gpt-transcribe 확정, 안전장치 5개), `dev-a-rules.md`(M1 책임, 외부 호출 제한 시간, 지연 예산 STT 0.8초), 계약 1.5.1, Fable 검토(2026-12-15). 계약 1.5.2가 먼저 병합되고, 서버 구현은 그다음 단계다.

## 1. 흐름과 주소

1. 단말(M1)은 버튼을 누르는 동안만 녹음한다(16kHz 모노). 끝나면 `POST /v1/sessions/{session_id}/stt`에 WAV를 그대로 올린다.
   - 본문은 `Content-Type: audio/wav` 날바이트다. multipart가 아니라서 새 실행 의존성(python-multipart)이 필요 없다.
2. 서버는 받아쓰기한 뒤 `SttResult {status: ok|noisy|empty|failed, text, stt_id, error_code, say}`를 돌려준다.
   - `text`는 ok일 때만 채운다.
   - `error_code`는 닫힌 목록 STT_NOISY·STT_EMPTY·STT_USE_TOUCH·STT_FAILED다. 셸은 이 값을 브리지 error로 그대로 낸다.
   - `say`는 ok가 아닐 때의 짧은 안내다. 문장 3~4개는 `server/stt/` 안에 두고 `nlu/templates.py`는 건드리지 않는다.
3. ok면 화면은 그 text로 평소처럼 `POST /v1/turns`(input_mode voice)를 보내고 `TurnCreate.stt_id`를 함께 넣는다. stt_id는 voice에만 넣을 수 있다(아니면 422).
4. 턴과 잇기(결정):
   - 서버는 stt_id를 세션별로 메모리에만 60초 둔다. 그 세션의 것이고 아직 쓰지 않았을 때만 턴에 잇는다.
   - 이을 때 **서버가 받아쓴 글로 턴을 돈다**. 단말 글은 비교만 하고, 다르면 지표 `stt_text_mismatch`만 남긴다.
   - stt_id가 없거나 만료됐거나 남의 것이면 예전처럼 단말 글로 돈다. 지표 `stt_link`에는 missing·expired·foreign 중 하나를 남긴다.
   - 같은 request_id로 다시 보낸 턴(재전송)은 예전 결과를 그대로 돌려준다. 구현 때 테스트를 하나 둔다.
5. `GET /v1/speech/{speech_id}`(응답 소리)는 1.5.2에서 주소만 선언한다. 늘 404 NOT_FOUND이고, 셸은 404면 내장 TTS로 읽는다. `TurnReply.speech_id`는 칸만 둔다.
6. 구현 전 STT 주소는 200, `status: failed`, `error_code: STT_FAILED`, say = 터치 안내다(1.5.2).

응답 규칙:
- 422 VALIDATION_ERROR: WAV가 아니거나 크기 상한을 넘을 때만.
- 그 밖은 모두 200 + status로 답한다.
  - 0.3초보다 짧은 녹음은 empty(다시 말하기)다.
  - 엔진 실패·시간 초과·하루 한도·꺼짐·자체 빈도 초과는 failed + STT_FAILED다.
- PROVIDER_RATE_LIMITED(외부 API 한도)는 자체 제한에 쓰지 않는다.

## 2. 힌트(keywords)

- 따로 기억하지 않고, 요청이 온 순간의 세션 상태에서 계산한다.
- 순서: 걸린 질문의 변경안 장소 → 목적지 → 지금 후보 목록의 위 2곳. 이 순서로 **최대 3개**, 장소 이름만 넣는다.
- 같은 이름은 하나만 넣는다. 줄바꿈이나 `<`·`>`가 있는 이름은 뺀다(API가 요청 전체를 거절한다).
- 가족 호칭은 넣지 않는다(결정).
- 맞는 장소가 없으면 힌트 없이 부른다.
- 서버 ⑤·⑥ 작업과 겹치지 않게 core.py·pipeline.py는 읽기 함수만 부른다.

## 3. 제한 값 (환경 변수, 범위 밖이면 기본값 + 시작 로그)

| 항목 | 값 |
|---|---|
| 켜기 | `STT_ENGINE` 비움(기본)=꺼짐: 부르지 않고 `failed`. 키는 `OPENAI_API_KEY`(STT 전용), `openai`인데 키가 없으면 `failed` |
| 엔진 고르기 | `STT_ENGINE=openai|fake`. fake는 키 없이 정해진 글을 돌려준다(Android 왕복 확인용, 서버 실행에서도 고를 수 있다) |
| 녹음 | WAV PCM 16bit, 모노, 16kHz. 크기 512KB 이하(15초 × 32KB + 머리)이고, 넘으면 422. 15초를 넘는 녹음도 크기로 막힌다. 0.3초 미만은 empty |
| 자체 제한 시간 | 연결 0.5초, 호출 전체 3.0초(`STT_TIMEOUT_S`, 0.5~5). 보고서 중앙값 0.8초. 재시도 없음 |
| 스레드 | 표준 라이브러리 호출을 STT 전용 풀(2개)에서 마감 시각까지만 읽는다(`openai_client.py`와 같은 방식, 그 파일은 고치지 않고 `server/stt/`에 따로 둔다) |
| 세션당 빈도 | 받는 중에 새 녹음이 오면 새것을 받는다. 세션당 2개까지 받고 앞의 결과는 버린다. 1분에 20개를 넘으면 failed |
| 하루 한도 | `STT_DAILY_BUDGET_USD=1`과 `STT_DAILY_CALLS=1000`. 먼저 닿는 쪽에서 그날은 failed + 로그 한 줄. 비용은 응답 `usage`로 셈한다 |
| prompt | 설정값 `STT_PROMPT`. 기본 "차 안에서 운전자가 나들이 비서에게 하는 한국어 말입니다. 짧은 대답, 장소 이름, 시각, 번호가 나옵니다." |
| 소음 게이트 | WADA-SNR 3dB 미만이면 부르지 않고 `noisy`. 계산 코드를 주인에게 받을 때까지 `STT_NOISE_GATE=off`로 둔다. **게이트가 꺼져 있는 동안은 소음 보호가 없다. 리허설 전까지 남는 위험이다.** 켜는 자리(`STT_NOISE_GATE`)만 있고 계산식·기준 값은 아직 없다 |

## 4. 빈 결과·소음 규칙

- 결과 글이 비었거나 문장부호·공백뿐이면 `empty`다. 0.3초 미만 녹음도 그렇다.
- 세션에서 **처음** empty면 STT_EMPTY, "다시 말씀해 주세요"다.
- **연속 두 번째부터**는 STT_USE_TOUCH, "화면으로 눌러 주세요"다.
- ok가 한 번 오면 셈을 0으로 되돌린다.
- `noisy`는 첫 번째부터 STT_NOISY, "주변이 시끄러워요, 화면으로 눌러 주세요"다.
- STT 결과는 승인을 다시 묻게만 쓰고, 통과시키는 데 쓰지 않는다.
  - 짧은 수락 재확인(보고서 안전장치 2)은 이번에 더하지 않는다(결정).
  - 지금 게이트는 음성 승인에 "확정할까요?" 질문을 이미 건다.

## 5. 지표 (남기는 것 / 남기지 않는 것)

- 남긴다: 새 지표 `stt_completed` 1건.
  - status, failure(이유 코드: timeout·http_429·network·budget·calls·rate·disabled·short 등), audio_ms, bytes, hint_count, snr_db(게이트가 켜졌을 때, 0.1 단위).
  - api_ms(엔진 호출 시간), server_ms(받기부터 응답까지), cost_usd 추정, model, stt_id.
  - `turn_completed`의 payload에는 stt_id, stt_link, stt_api_ms만 더한다.
- 남기지 않는다: 오디오, 받아쓴 글, 힌트 장소 이름, 키, 요청·응답 본문.
  - 오디오는 호출이 끝나면 버린다. 받아쓴 글은 턴에 잇기 위해 메모리에만 60초 둔다.
  - 로그는 이유 코드만 남기고, 예외 메시지는 버린다(`llm.py`와 같은 규칙).

## 6. OpenAI 호출 (보고서 값, 공식 API 참조로 이름 확인 2026-12-15)

- `POST https://api.openai.com/v1/audio/transcriptions`, multipart/form-data(공식 참조 확인). 서버가 표준 라이브러리로 직접 만든다.
- 보내는 칸(이름은 공식 참조에서 확인했다):
  - `model=gpt-transcribe`(권장 모델. gpt-4o 계열은 2027-02-26 종료 예정).
  - `file`(wav 지원, 25MB 이하).
  - `response_format=json`.
  - `languages=["ko"]`: gpt-transcribe 전용 배열. 단수 `language`와 같이 보내지 않는다.
  - `prompt`: 설정값 `STT_PROMPT`(3절의 기본 문구. 보고서 문구 "차 안에서 가족이 경유지 제안에 짧게 대답하는…"에서 바꿨다).
  - `keywords=[힌트]`: gpt-transcribe 지원. 한 줄짜리 글만 넣는다. `<`, `>`, 줄바꿈이 있으면 요청 전체가 거절되므로 서버가 그런 이름을 힌트에서 뺀다.
- multipart에서 배열 칸을 보내는 모양: [확인됨, 한 번] 주인의 첫 실제 호출에서 요청 칸 `model`, `response_format`, `languages`(배열), `prompt`, `file`이 모두 받아들여졌고 배열 칸도 거절되지 않았다. 이 호출에서 `keywords`는 보내지 않았으므로 `keywords`는 아직 [확인 필요]다.
- 응답은 `text`와 `usage`(토큰 또는 초)를 쓴다. [확인됨, 한 번] 첫 호출의 `usage`는 초 단위(8.0초)였다(녹음은 7.04초). 신뢰도(confidence·logprobs)는 gpt-transcribe에 없는 것으로 보인다 [확인 필요]. 신뢰도 칸은 두지 않는다.
- 단가 단위(분당 또는 토큰당): 첫 호출의 `usage`가 초 단위로 왔으므로 분당으로 셈하는 쪽과 맞다. 다만 단가(분당 $0.006)는 청구서로 확인하기 전이라 [미확인]이다. 하루 한도는 응답 `usage`로 셈하고, 단가는 설정값으로 둔다.
- 첫 실제 호출 결과(주인이 직접 해 본 값, 한 번뿐): 녹음 7.04초(225,358바이트), 첫 호출 성공, 응답 1.61초, 16글자를 정확히 인식했다. 이 한 번의 추정 비용은 약 $0.0007이다(미확인 단가 기준). **한 번만 해 본 값이라 평균·분포로 쓰지 않는다.** 이 키는 이후 OpenAI 쪽에서 무효화되어(401 invalidated) 재시험을 하지 못했다. 같은 조건의 재시험과 소음·여러 길이 녹음은 새 키로 다시 해야 한다. 키 값은 문서와 저장소에 적지 않는다.
- 일반 호출(스트리밍 안 함), 재시도 없음.
- 예비 엔진 CLOVA는 이번 범위 밖이다. 엔진은 `transcribe(wav, hints) -> {text, latency_ms}` 뒤에 두어 나중에 바꿀 수 있게 한다.

## 7. 정한 것(Fable 검토, 2026-12-15)

1. 힌트에 가족 호칭은 넣지 않는다.
2. 짧은 수락 재확인은 이번에 더하지 않는다. STT 결과는 승인을 다시 묻게만 쓰고 통과시키는 데 쓰지 않는다.
3. 서버가 받아쓴 글을 쓰고, 단말 글은 비교만 한다.
4. 구현 전 STT 주소는 200, status failed, error_code STT_FAILED, 터치 안내다.

## 8. 서버 STT 구현 PR로 미루는 것(PR #58 검토)

- SttResult 짝 검사: ok인데 text 없음, failed인데 error_code 없음, ok인데 error_code 있음은 거절한다.
- 크기 상한은 본문을 다 읽기 전에 막는다(Content-Length와 읽는 중 누적 크기).
- 릴리스 빌드의 셸은 빌드에 정한 서버 주소와 출처가 같은 stt_url·speech_url만 받는다(Android PR).
- test_contract_151의 버전 비교는 글자 비교라 1.5.10에서 틀린다(사소, 그때 고친다).
- 셸 쪽 실패(네트워크·200 아님·시간 초과 4초·깨진 응답)는 셸이 say 없이 STT_FAILED를 낸다. 수요일까지 단말 STT 자동 전환은 없다(BRIDGE.md).

## 9. 구현에서 정한 것(2026-12-15)

- 턴과 잇기 지표는 `turn_completed`에 더하지 않고 별도 지표 `stt_link`(잇기 결과·stt_id·엔진 호출 ms)로 남긴다. 글이 다르면 `stt_text_mismatch` 한 건이 더 남는다.
- 약속한 형식(16kHz 모노 PCM16)이 아닌 WAV는 422다. 이미 이은 stt_id를 다시 쓰면 `used`로 남기고 단말 글로 돈다.
- 짝 검사는 세 경우만(ok인데 text 없음, ok인데 error_code 있음, failed인데 error_code 없음) 거절한다.
- 소음 게이트 기본값은 `off`이고 코드는 계산하지 않는다(소음 보호 없음).
