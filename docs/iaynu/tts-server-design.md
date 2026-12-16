# 서버 TTS 설계 메모 (개발 A, 2026-12-15 가짜 엔진, 2026-12-16 OpenAI 엔진·미리 만든 소리)

근거: 계약 1.5.2(`contracts/BRIDGE.md`의 `speak(text, turn_id, {speech_url})`, `GET /v1/speech/{speech_id}`, audio/mpeg, 404면 내장 TTS), `server/schemas.py`의 `TurnReply.speech_id`, `dev-a-rules.md`(지연 예산 TTS 첫 음 0.5초, 외부 호출 제한 시간), `stt-server-design.md`(설정·한도·로그 규칙 본보기), `tools/tts-test-kit/`(후보 엔진 호출 모양, PR #59). PR #86 후속은 Fable 검토 결정(2026-12-16)을 따랐다. 계약은 바꾸지 않는다.

## 1. 흐름

1. 서버가 응답 문장을 만들면(`pipeline._render`, 모드 안내 `core._set_mode`, 준비 질문 `POST /v1/trips/{id}/ask`) 그 문장의 소리를 캐시에서 찾거나 만든다.
2. 소리가 있으면 `TurnReply.speech_id`를 채운다. 화면은 `speech_url`을 만들어 `speak()`에 넘기고, 셸이 `GET /v1/speech/{speech_id}`로 받아 재생한다.
3. 소리가 없으면(꺼짐·턴 대기 시간 초과·실패·한도·글자 상한) `speech_id`는 null이고 지금처럼 단말 TTS로 읽는다. GET은 캐시에 없으면 404 NOT_FOUND다.

## 2. speech_id와 캐시

- `speech_id = "sp-" + HMAC-SHA256(프로세스 비밀값, 만든 조건 + 문장)` 앞 32자리. 만든 조건은 엔진·모델·음성·지시문 해시·발음 규칙 해시다(`tts.engine.conditions`). 같은 조건·같은 문장이면 같은 ID다. 비밀값은 프로세스마다 새로 만든다(고정 비밀값은 두지 않는다). ID에 문장이 드러나지 않고, 재시작하면 옛 ID는 모두 404다.
- **시작 때 엔진을 부르지 않는다. 미리 만든 파일만 읽는다.** `TTS_PREGEN_DIR`(비우면 안 읽음)의 `index.json`과 소리 파일을 서버 시작(lifespan) 때 메모리에 올린다(`tts/pregen.py`). 서버는 올릴 글을 안다: 템플릿의 자리표시 없는 문장 + 모드 안내 문장(`core.ANNOUNCE_TEXT`) + `TTS_PREGEN_TEXTS` 파일의 글(시연 대본의 동적 문장). 파일 이름은 글의 SHA-256 앞 16자 + `.mp3`이고, 서버가 글에서 계산한 이름만 읽는다(`index.json`의 파일 이름은 믿지 않는다). 그 프로세스의 비밀값으로 speech_id를 계산해 넣는다.
  - `index.json`의 `conditions`가 지금 설정과 다르면(음성·지시문·모델·발음 규칙을 바꿨거나, 조건이 없는 옛 파일) 하나도 올리지 않는다. 로그에는 다른 항목 이름만 남긴다.
  - 파일마다 크기 상한(4MB)과 MP3 모양(`check_audio`)을 보고, 고정 소리 합은 `TTS_CACHE_MB`를 넘지 않는다.
  - 로그는 올린 수·없는 수만(`TTS 미리 만든 소리: N개 올림, M개 없음`). 글·파일 이름은 남기지 않는다.
- 캐시는 메모리에만(디스크 아님) 둔다. 미리 만든 고정 소리는 LRU 밖에 따로 둔다(동적 문장이 밀어내지 못한다). 동적 소리는 크기 상한 `TTS_CACHE_MB`(기본 16MB)를 넘으면 가장 오래 안 쓴 것부터 버린다(LRU). 상한보다 큰 소리 하나는 넣지 않고 ID도 주지 않는다. 캐시에는 소리 바이트만 있고 문장 글은 없다.
- 모드 안내(버튼 `PUT /v1/sessions/{id}/mode`)는 잠금 안의 동기 경로라 기다릴 수 없다. core는 캐시만 본다(`speech_cached`). 미리 만든 파일이 올라와 있으면 첫 안내부터 소리가 붙는다. 없으면 그 요청이 안내 고정 문장 5개를 **뒤에서 만들기 시작만** 하고(`warm_soon`, 기다리지 않는다) 이번 안내는 단말 TTS로 읽는다.

## 3. 제한 값

| 항목 | 값 |
|---|---|
| 켜기 | `TTS_ENGINE` 비움·`none`(기본)=꺼짐: 지금과 같다(speech_id null, GET 404). `fake`=무음 MP3. `openai`=gpt-4o-mini-tts. `google`은 이름만 있고 꺼진 채 둔다 |
| 턴 대기 시간 | 엔진별 기본값: `fake` 0.6초, `openai` 1.5초. `TTS_ENGINE_TIMEOUT_S`(0.1~1.5초)가 있으면 그 값. 턴 경로는 min(대기 시간, 턴에 남은 시간 − 0.1초), 0.05초 미만이면 부르지 않는다 |
| 시간 초과 | 턴은 대기 시간까지만 기다리고, 넘으면 이번 턴은 speech_id null이다. 호출은 끊지 않고 마감(`CALL_DEADLINE_S` 4초, 스레드도 이때 끝난다)까지 받아 캐시에 넣는다. 다음에 같은 문장이 오면 캐시에서 준다. 재시도 없음 |
| 합치기 | 같은 speech_id를 만드는 중이면 새로 부르지 않고 그 호출을 함께 기다린다(턴 취소·시간 초과로 기다리기를 그만둬도 호출은 계속된다) |
| 하루 한도(KST) | 호출 수 `TTS_DAILY_CALLS`(2000)·글자 수 `TTS_DAILY_CHARS`(100000). 호출을 시작할 때 한 번만 센다(합친 호출·캐시 적중은 세지 않는다). 먼저 닿는 쪽에서 그날은 만들지 않는다(로그 한 줄) |
| 문장 글자 상한 | `TTS_MAX_CHARS`(300). 넘으면 만들지 않는다 |
| 미리 만든 소리 | `TTS_PREGEN_DIR`(폴더), `TTS_PREGEN_TEXTS`(더 올릴 글 목록 파일). 비우면 안 읽는다 |
| OpenAI 설정 | 모델·기본 음성·기본 지시문은 `server/tts/tts_defaults.json`. 음성 `TTS_OPENAI_VOICE`, 지시문 `TTS_OPENAI_INSTRUCTIONS`(환경 변수가 우선) |
| 키 | 환경 변수 `OPENAI_API_KEY`만 |

## 4. 남기는 것 / 남기지 않는 것

- 남긴다: 로그에 이유 코드만(`TTS timeout`, `TTS failed: http_429`, 하루 한도 한 줄, 시작 때 올린 수·없는 수). 서비스 안 셈(`TtsService.stats`: made·hit·timeout·failed·limit·too_long·joined)과 `GET /v1/metrics/summary`의 `metrics.tts`(켜짐·엔진·셈·오늘 호출 수·글자 수·진행 중 호출 수·고정 소리 수·시작 때 올린 결과). 지표 모양은 `MetricsSummary.metrics`(자유 사전)라 계약 변경이 없다.
- 남기지 않는다: 문장 글, 만든 소리, 키, 요청·응답 본문. 예외 메시지는 버린다. MetricEvent는 더하지 않는다.

## 5. 엔진

- 인터페이스: `TtsEngine.synthesize(text) -> MP3 바이트`(`server/tts/engine.py`). 턴 대기 시간은 서비스가, 호출 마감은 엔진이 건다.
- 가짜(`fake`): 글자 수에 비례하는 무음 MP3(MPEG-1 Layer III 프레임). `TTS_FAKE_RESULT=ok|failed`, `TTS_FAKE_DELAY_MS`.
- OpenAI gpt-4o-mini-tts(`OpenAiTtsEngine`): 스레드 풀(2개)에서 표준 라이브러리로 한 번 부른다(재시도 없음, 리다이렉트 안 따름). 엔진에 보내는 글은 발음 표기(`tts/speak.py`, `speak_rules.json`)를 거친다. 시각 낱말은 되읽기(`app/times.label`)와 같다(00:00 자정, 12:00 정오, 00:MM 밤 열두 시, 12:MM 낮 열두 시). **문서상 2027-01-06 종료 예정**이다. [확인 필요] 장기 대체 모델.
- Google Chirp 3 HD(`GoogleChirpEngine`): 구현 전.
- 미리 만들기: `python -m scripts.pregen_tts`(기본은 호출 없이 어림, `--run`일 때만 부름, `--texts 파일`로 글 추가). `index.json`에 만든 조건을 적고, 옛 조건과 다르면 있는 파일도 다시 만든다.
- 실제 호출 시험: `python -m scripts.tts_smoke`(기본은 계획만, `--run`일 때만 부름). 호출마다 연결 시간(TCP+TLS)과 전체 시간을 따로 찍는다(연결 재사용이 필요한지 정하는 측정, 재사용은 아직 구현하지 않음).

## 6. 남은 것

- [확인 필요] 계약 문구: `schemas.TurnReply.speech_id` 설명("아직 서버가 채우지 않는다, 늘 null")과 `GET /v1/speech` 응답 설명("아직 구현 전이라 늘 NOT_FOUND"), `BRIDGE.md`의 "지금 서버는 speech_id를 채우지 않고"는 고치지 않았다(계약 변경 금지 범위). 다음 계약 정리 때 "TTS_ENGINE이 켜졌을 때만 채운다"로 고친다.
- 턴 지연: 캐시에 없는 문장은 턴 응답이 최대 1.5초(OpenAI) 늦어진다. 고정 문장과 시연 대본 문장은 미리 만든 파일로 0초다. smoke 측정 뒤 다시 정한다.
- 연결 재사용: smoke의 연결 몫을 보고 정한다.
- 여러 서버를 띄우면 하루 한도·캐시가 서버마다 따로다(지금은 1개 전제).
