# JARVIS 아키텍처

## 개발 환경과 기술 선택

| 영역 | 선택 | 판단 근거 |
| --- | --- | --- |
| 실행 환경 | Windows, Python 3.12, Node.js LTS | 팀의 개발 기준에 맞췄습니다. 작업 폴더에서 Python 3.12.10, Node.js 26.13.0, npm 11.20.0을 사용했습니다. |
| 백엔드 | FastAPI, HTTPX, Pydantic Settings | 세션 생성과 키 관리를 서버에 두고 팀 API의 입력과 출력을 타입으로 검증할 수 있습니다. |
| 프런트엔드 | React, TypeScript, Vite | 브라우저의 마이크와 WebRTC를 사용하고 자막과 연결 상태를 같은 화면에서 확인할 수 있습니다. |
| 음성 모델 | OpenAI Realtime GA, `gpt-realtime-2.1-mini` | 음성을 직접 입출력하며 WebRTC와 후속 Function Calling을 지원합니다. 모델을 환경변수로 교체할 수 있습니다. |
| 발화 감지와 자막 | Server VAD, `gpt-4o-mini-transcribe` | 발화의 시작과 끝을 이벤트로 받아 화면 상태를 갱신합니다. 입력 자막은 별도 전사로 생성합니다. |
| 로컬 호출어 | Vosk 한국어 모델, AudioWorklet, 루프백 WebSocket | 음성 세션을 열기 전까지 이 PC에서 “자비스”를 감지합니다. |
| 여행 도구 | FastAPI, Realtime Sideband WebSocket, Pydantic | 서버가 도구 입력을 검증하고 모의 세션 상태와 사용자 승인을 관리합니다. |
| 능동 알림 | 메모리 이벤트 큐, SSE, Realtime Sideband | 만료와 중복을 처리하고 콘솔의 대화 상태에 맞춰 음성 안내를 시작합니다. |
| 저장소 | 세션과 브라우저 메모리 | Realtime 세션 안에서 앞선 발화를 참조합니다. 콘솔 자막과 연결 기록은 현재 페이지 메모리에 둡니다. |

- [OpenAI Realtime mini 모델](https://developers.openai.com/api/docs/models/gpt-realtime-2.1-mini)
- [브라우저에서 Realtime API 연결](https://developers.openai.com/api/docs/guides/voice-webrtc?voice-api=realtime)
- [OpenAI 발화 감지](https://developers.openai.com/api/docs/guides/realtime-vad)
- [Vite 실행 환경](https://vite.dev/guide/)
- [브라우저 마이크 권한](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)

## 음성 처리 방식 비교

| 항목 | Speech-to-Speech | STT → LLM → TTS |
| --- | --- | --- |
| 흐름 | 모델이 들어오는 오디오를 받아 바로 음성으로 응답합니다. | 음성을 텍스트로 변환하고, 텍스트 답변을 생성해 다시 음성으로 합성합니다. |
| 반응 속도 | 단계 사이의 네트워크 왕복이 줄어듭니다. 실제 지연은 모델과 네트워크에 따라 측정합니다. | 전사와 응답과 합성을 순서대로 연결합니다. 각 단계가 스트리밍되면 일부 지연을 겹칠 수 있습니다. |
| 음성 정보 | 음성 모형에 억양과 말하는 속도가 전달됩니다. | 언어 모델에는 STT 결과가 전달됩니다. 억양 등의 정보가 필요하면 별도로 전달해야 합니다. |
| 제어와 교체 | 세션 이벤트와 제공업체의 오디오 기능에 맞춰 구현합니다. | 오류 원인을 단계별로 추적할 수 있고 전사·모델·합성을 독립적으로 교체할 수 있습니다. |
| 비용 확인 | Realtime 오디오 및 텍스트 토큰과 자막 전사 사용량을 확인합니다. | 선택한 세 가지 서비스의 단가와 사용량을 각각 계산합니다. |

Phase 1은 Speech-to-Speech를 사용합니다. UI 상태 전이와 WebRTC 수명 주기를 별도 모듈에 두었습니다. 대체 엔진이 필요해지면 동일한 음성 상태와 자막을 제공하도록 연결 계층을 추가할 수 있습니다.

Gemini Live API도 양방향 음성, 자막, 끼어들기와 Function Calling을 제공합니다. 직접 연결은 WebSocket의 PCM 오디오 입출력을 사용합니다. 이번 브라우저 MVP는 기본 미디어 트랙으로 마이크와 재생을 연결할 수 있는 OpenAI WebRTC를 선택했습니다. 두 모델의 한국어 품질과 지연은 같은 음성 자료로 비교할 수 있습니다. [Gemini Live API 공식 문서](https://aistudio.google.com/docs/live-api)

## 음성 처리 파이프라인

```mermaid
sequenceDiagram
    participant B as 브라우저
    participant F as FastAPI
    participant O as OpenAI Realtime
    B->>F: POST /api/realtime/session · SDP offer
    F->>O: multipart SDP와 세션 설정 · 서버 API 키
    O-->>F: SDP answer
    F-->>B: SDP answer
    B->>O: WebRTC 마이크 오디오
    O-->>B: WebRTC 응답 음성 · 스피커
    O-->>B: 데이터 채널 · VAD, 자막, 응답 상태
```

SDP는 오디오 연결에 필요한 코덱과 전송 정보를 협상합니다. 음성 미디어는 WebRTC 트랙에서 흐릅니다. 발화 감지와 자막 이벤트는 같은 연결의 데이터 채널로 전달됩니다. 브라우저는 마이크 요청 시 소음 억제, 에코 제거, 자동 게인 조절을 요청합니다. 적용 여부는 브라우저와 장치에 따라 달라집니다. FastAPI를 경유하는 요청에는 세션 설정과 SDP가 들어갑니다. [MDN 미디어 제약 설정](https://developer.mozilla.org/en-US/docs/Web/API/Media_Capture_and_Streams_API/Constraints)

콘솔은 대기 → 연결 중 → 청취 대기 → 듣기 → 응답 준비 → 재생 → 청취 대기 순서로 상태를 갱신합니다. VAD가 발화 시작을 보고하면 화면을 듣기 상태로 전환합니다. OpenAI가 응답 취소와 오디오 버퍼 정리를 처리합니다. 연결이 끊기면 이전 피어를 닫고 새 세션으로 한 번 자동 재연결합니다. 화면에 남은 자막은 참조용으로 제공되며 새 모델 세션에는 전송하지 않습니다. 새로 수동 시작할 때 자막과 기록을 초기화합니다. [OpenAI Realtime 이벤트](https://developers.openai.com/api/reference/resources/realtime/server-events)

## 폴더 구조

```text
javis/
  backend/
    app/                  FastAPI, 환경변수, Realtime 세션 생성
    tests/                OpenAI 모의 전송을 이용한 API 검증
    requirements*.txt     백엔드와 테스트 의존성
  frontend/
    src/voice/            WebRTC 연결, 세션 제어, 자막·상태 전이
    src/App.tsx           음성 콘솔과 파형
    tests/                음성 이벤트 처리 검증
    package-lock.json     프런트엔드 의존성 잠금
  docs/
  .env.example
  .gitignore
  README.md
```

## 단계별 구현 계획

| 단계 | 구현 및 완료 조건 |
| --- | --- |
| 0 | Python·Node.js 환경과 API 인증 구성을 마련합니다. 의존성 설치와 빌드, 개발 서버 실행을 확인합니다. |
| 1 | 한국어 마이크 음성·응답·자막을 연결합니다. 연속 질의에서 앞선 발화를 참조하는지 실제 OpenAI 세션으로 확인합니다. |
| 2 | 한국어 호출어의 장치 내 감지와 대기 복귀를 추가합니다. 호출어 뒤에 이어진 명령, 에코·소음, 응답 중 끼어들기를 실제 장치에서 검증합니다. |
| 3 | 서버에서 Function Calling과 Pydantic 입출력 검증을 구현합니다. 여행 모의 도구, 기억과 변경 승인 흐름을 검증합니다. |
| 4 | 외부 서비스 이벤트를 받아 만료·중복·우선순위를 처리합니다. 대화 유휴 시 음성으로 알리고 응답을 후속 도구 실행에 연결합니다. |
| 5 | 팀 API의 인증과 실제 어댑터를 연결합니다. 음성 품질, 응답 시간, 비용, 재연결을 환경별로 계측합니다. |

Phase 2는 로컬에서 실행되는 Vosk 한국어 모델을 사용합니다. AudioWorklet은 마이크 샘플을 16 kHz 단일 채널 PCM으로 변환하고 같은 PC의 WebSocket으로 보냅니다. 호출어만 감지하면 음성 세션을 열어 짧게 인사합니다. 이어지는 명령이 있으면 해당 발화 클립을 세션이 열린 뒤 WebRTC로 전달하고, 재생이 끝나면 송신 트랙을 마이크로 바꿉니다. 로컬 모델이 만든 전사는 호출어 확인에 사용합니다. 발화 클립은 메모리에서만 처리합니다. [Vosk 음성 인식](https://alphacephei.com/vosk/)

음성 응답 중에는 OpenAI Server VAD가 새 발화를 찾으면 진행 중인 응답을 중단합니다. 브라우저는 장치가 적용한 소음 억제, 에코 제거, 자동 게인 설정을 표시합니다. 청취 대기가 60초 계속되면 Realtime 세션을 닫습니다. 호출어를 켜 둔 경우 로컬 감지를 다시 시작합니다. 브라우저 백그라운드 실행은 OS와 브라우저의 마이크·오디오 정책에 영향을 받습니다. [브라우저 미디어 트랙 설정](https://developer.mozilla.org/en-US/docs/Web/API/MediaStreamTrack/getSettings)

Phase 3에서 브라우저는 WebRTC로 음성을 주고받고 FastAPI는 같은 통화에 별도 WebSocket으로 붙어 도구를 실행합니다. 서버는 완료된 도구 호출 ID를 한 번만 처리하고 결과를 대화에 돌려줍니다. 모의 여행 데이터와 승인 대기 변경안은 통화별로 보관합니다. 변경안과 다음 발화의 전사를 확인한 뒤 승인된 변경을 적용합니다. [OpenAI Realtime 서버 제어](https://developers.openai.com/api/docs/guides/voice-server-controls?api=realtime&voice-api=realtime)

Phase 4에서는 위치 계산과 알림 여부를 규칙으로 결정합니다. 창이 열려 있고 능동 알림이 켜진 콘솔은 SSE의 큐 변경을 받습니다. 음성 세션이 대기 중이면 새 세션을 열고, 대화 또는 승인 처리 중에는 큐에 보관합니다. 서버가 안내 문장을 만들어 Realtime의 음성 응답으로 전달합니다. 알림 이후의 사용자 음성 요청은 기존 도구와 승인 경로를 사용합니다.

## 오류와 비용

| 검증할 문제 | 대응 |
| --- | --- |
| 권한 거부나 장치 해제 | 마이크 권한 오류를 안내하고 장치 해제 시 트랙과 세션을 닫습니다. |
| 방화벽이나 연결 실패 | 로컬 상태 API와 SDP 단계, 미디어 연결 실패를 구분해 기록합니다. 연결 후 끊김은 새 세션으로 한 번 복구합니다. |
| 소음으로 인한 잘못된 발화 감지 | 브라우저의 처리 기능 적용 여부를 확인하고, 발화 누락과 오탐을 함께 비교해 VAD 설정을 조정합니다. |
| 자막과 모델 해석의 차이 | Korean ASR 자막과 응답의 의도 정확도를 각각 확인합니다. 입력 자막은 모델의 음성 이해 과정과 별도로 생성됩니다. |
| 외부 이벤트와 대화 충돌 | Phase 4에서 활성 발화 중 일반 이벤트는 큐에 보관하고 만료된 이벤트는 건너뜁니다. |

Phase 1은 mini 모델, 짧은 한국어 지시, 응답당 최대 512 토큰을 사용합니다. 대화가 끝나면 세션을 닫습니다. Phase 2의 로컬 호출어 감지는 대기 중 Realtime 연결을 만들 필요를 줄입니다. Phase 5에서는 OpenAI의 응답별 사용량과 전사 사용량을 별도로 집계하고, 캐시 입력과 출력의 요율을 구분해 세션별 비용을 계산합니다. [OpenAI 공식 요금표](https://developers.openai.com/ko-KR/api/docs/pricing)
