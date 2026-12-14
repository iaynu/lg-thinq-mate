# 서버 TTS 설계 메모 (개발 A, 2026-12-15, 가짜 엔진까지)

근거: 계약 1.5.2(`contracts/BRIDGE.md`의 `speak(text, turn_id, {speech_url})`, `GET /v1/speech/{speech_id}`, audio/mpeg, 404면 내장 TTS), `server/schemas.py`의 `TurnReply.speech_id`, `dev-a-rules.md`(지연 예산 TTS 첫 음 0.5초, 외부 호출 제한 시간), `stt-server-design.md`(설정·한도·로그 규칙 본보기), `tools/tts-test-kit/`(후보 엔진 호출 모양, PR #59). 계약은 바꾸지 않는다.

## 1. 흐름

1. 서버가 응답 문장을 만들면(`pipeline._render`, 모드 안내 `core._set_mode`, 준비 질문 `POST /v1/trips/{id}/ask`) 그 문장의 소리를 캐시에서 찾거나 만든다.
2. 소리가 있으면 `TurnReply.speech_id`를 채운다. 화면은 `speech_url`을 만들어 `speak()`에 넘기고, 셸이 `GET /v1/speech/{speech_id}`로 받아 재생한다.
3. 소리가 없으면(꺼짐·제한 시간 초과·실패·한도·글자 상한) `speech_id`는 null이고 지금처럼 단말 TTS로 읽는다. GET은 캐시에 없으면 404 NOT_FOUND다.

## 2. speech_id와 캐시

- `speech_id = "sp-" + HMAC-SHA256(프로세스 비밀값, 엔진 이름 + 문장)` 앞 32자리. 같은 문장이면 같은 ID라서 고정 대사(templates의 닫힌 문장, 모드 안내)는 처음 요청 때 한 번 만들고 그 뒤로는 캐시의 ID를 그대로 쓴다. **서버 시작 때 미리 만들지 않는다.** ID에 문장이 드러나지 않고, 재시작하면 옛 ID는 모두 404다.
- 캐시는 메모리에만(디스크 아님) 둔다. 크기 상한 `TTS_CACHE_MB`(기본 16MB)를 넘으면 가장 오래 안 쓴 소리부터 버린다(LRU). 상한보다 큰 소리 하나는 넣지 않고 ID도 주지 않는다. 캐시에는 소리 바이트만 있고 문장 글은 없다.
- 모드 안내(버튼 `PUT /v1/sessions/{id}/mode`)는 잠금 안의 동기 경로라 기다릴 수 없다. 그래서 그 요청 처음에 안내 고정 문장 5개를 함께 만들어 두고(`warm`, 이미 있으면 그대로), core는 캐시만 본다(`speech_cached`).

## 3. 제한 값

| 항목 | 값 |
|---|---|
| 켜기 | `TTS_ENGINE` 비움·`none`(기본)=꺼짐: 지금과 같다(speech_id null, GET 404). `fake`=무음 MP3. `google`·`openai`는 이름만 있고 꺼진 채 둔다 |
| 엔진 제한 시간 | 0.6초(고정). 턴 경로는 min(0.6, 턴에 남은 시간 − 0.1초), 0.05초 미만이면 부르지 않는다. 넘으면 speech_id를 주지 않고 소리도 버린다. 재시도 없음 |
| 하루 한도(KST) | 호출 수 `TTS_DAILY_CALLS`(2000)·글자 수 `TTS_DAILY_CHARS`(100000). 먼저 닿는 쪽에서 그날은 만들지 않는다(로그 한 줄). 캐시 적중은 세지 않는다 |
| 문장 글자 상한 | `TTS_MAX_CHARS`(300). 넘으면 만들지 않는다 |
| 키 | 환경 변수만. 실제 어댑터를 구현할 때 `GOOGLE_API_KEY`(또는 `GOOGLE_ACCESS_TOKEN`)·`OPENAI_API_KEY`를 읽는다 |

## 4. 남기는 것 / 남기지 않는 것

- 남긴다: 로그에 이유 코드만(`TTS timeout`, `TTS failed: fake_failed`, 하루 한도 한 줄). 서비스 안 셈(`TtsService.stats`: made·hit·timeout·failed·limit·too_long).
- 남기지 않는다: 문장 글, 만든 소리, 키, 요청·응답 본문. 예외 메시지는 버린다. 지표(MetricEvent)는 이번에 더하지 않는다.

## 5. 엔진

- 인터페이스: `TtsEngine.synthesize(text) -> MP3 바이트`(`server/tts/engine.py`). 제한 시간은 서비스가 건다.
- 가짜(`fake`): 글자 수에 비례하는 무음 MP3(MPEG-1 Layer III 프레임). `TTS_FAKE_RESULT=ok|failed`, `TTS_FAKE_DELAY_MS`.
- Google Chirp 3 HD(`GoogleChirpEngine`): 구현 전. [확인 필요] API 키로 부를 수 있는지, REST 주소·JSON 이름, ko-KR 음성 이름, REST가 0.6초 안에 끝나는지(안 되면 StreamingSynthesize).
- OpenAI gpt-4o-mini-tts(`OpenAiTtsEngine`): 구현 전. **문서상 2027-01-06 종료 예정**이다. [확인 필요] 한국어 음성, 0.6초 안에 끝나는지, 장기 대체 모델.
- 실제 어댑터는 스레드에서 표준 라이브러리로 부를 때 같은 마감 시각까지만 읽어야 한다(STT 엔진과 같은 방식, 통합 규칙 14).

## 6. 남은 것

- [확인 필요] 계약 문구: `schemas.TurnReply.speech_id` 설명("아직 서버가 채우지 않는다, 늘 null")과 `GET /v1/speech` 응답 설명("아직 구현 전이라 늘 NOT_FOUND"), `BRIDGE.md`의 "지금 서버는 speech_id를 채우지 않고"는 이번 PR에서 고치지 않았다(계약 변경 금지 범위). 다음 계약 정리 때 "TTS_ENGINE이 켜졌을 때만 채운다"로 고친다.
- 실제 엔진 선정과 첫 실제 호출(청취 테스트 키트 결과 뒤, 주인).
- 턴 지연: 캐시에 없는 문장은 턴 응답이 최대 0.6초 늦어진다(지연 예산 TTS 0.5초 + 여유). 실제 엔진에서 다시 잰다.
- 여러 턴이 같은 새 문장을 동시에 만들면 엔진을 두 번 부른다(같은 ID라 캐시는 하나). 실제 엔진에서 비용이 문제면 합친다.
