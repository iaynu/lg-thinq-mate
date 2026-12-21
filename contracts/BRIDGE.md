# JS 브리지 (M1) 사용 안내

화면(UI)이 음성 입출력을 쓰는 방법이다. 타입은 `bridge.d.ts`, 브라우저 개발용 구현은 `fake-bridge.js`.
Android 셸(`android/`, 빌드·실행은 [android/README.md](../android/README.md))이 같은 모양의 `window.mateBridge`를 주입한다. 브라우저에서는 `fake-bridge.js`가 대신한다.

### Android 셸에서 달라지는 점

- **주입 방식**: WebView가 `mate-shim.js`를 페이지의 첫 스크립트보다 먼저 넣고(`androidx.webkit` `DOCUMENT_START_SCRIPT`), 지원하지 않는 WebView에서는 `onPageStarted`·`onPageFinished`에서 넣는다. 뒤쪽 경우 화면은 `DOMContentLoaded` 뒤에 `window.mateBridge`를 써야 안전하다. 안쪽은 `@JavascriptInterface` 객체 `MateNative`이고 `pickVideo`만 Promise로 감싼다.
- **출처 제한**: 브리지는 설정한 화면 주소와 같은 출처의 페이지에서만 동작한다. 다른 출처 링크는 기본 브라우저로 넘어간다. 화면 주소 덮어쓰기(인텐트 `url`, 저장값, `URL` 버튼)는 디버그 빌드에서만 되고, 릴리스는 빌드 기본값만 쓴다.
- **`error_code`**: 계약에서 목록이 정해지기 전이라 임시 값이다. `MIC_DENIED`, `STT_UNAVAILABLE`, `STT_ERROR_<안드로이드 코드>`, `TTS_INIT_FAILED`, `TTS_ERROR`, `PICK_FAILED`(디버그 샘플은 `SAMPLE_ERROR`).
- **`pickVideo()`**: `file_ref`는 `content://` URI다. 형식과 업로드는 계약의 [확인 필요]가 풀리면 정한다.
- **`mate:wake`**: 호출어 감지가 없어 디버그 샘플로만 나온다.
- **한계**: 에뮬레이터에서는 마이크 STT를 확인하지 못했다(실기기 필요). 반향 제거가 없어 TTS 중 STT를 켜면 자기 목소리를 들을 수 있다. 서명·릴리스 배포와 cleartext 제한은 아직 없다. 자세한 것은 `android/README.md`의 "알려진 한계".

## 함수와 이벤트

| 함수 | 하는 일 |
|---|---|
| `startListening(options?)` / `stopListening()` | 마이크 듣기 시작·중지. `options`(1.5.2)는 아래 "계약 1.5.2" |
| `speak(text, turn_id, options?)` | 읽어 주기. 재생 중이면 이전 것을 `tts_stopped`로 멈추고 새로 읽는다. `options.speech_url`(1.5.2) |
| `cancelSpeech()` | 재생 중지. 재생 중이 아니면 아무 일도 없다 |
| `pickVideo()` | 영상 파일 선택. `Promise<PickedVideo \| null>` |

이벤트는 `window`의 `mate:bridge` 하나로 오고 `detail.name`으로 구분한다. `detail`은 `server/schemas.py`의 `BridgeEvent`와 같아서 그대로 모아 `DeviceLogBatch.events`에 넣을 수 있다.

| name | `t_device` 외 필드 |
|---|---|
| `mate:wake` | 없음 |
| `stt_partial` | `text` |
| `stt_final` | `text`, `t_speech_end`, 서버 STT면 `stt_id`(1.5.2) |
| `speech_start` | `t_speech_start` |
| `tts_done` | `turn_id` (끝까지 읽음) |
| `tts_stopped` | `turn_id`, `t_stopped` (중간에 멈춤) |
| `error` | `error_code`, 있으면 `turn_id`, 서버 STT 안내면 `say`(1.5.2) |

## 사용 예시

화면이 들고 있을 상태는 네 가지다.

| 값 | 뜻 | 비우는 때 |
|---|---|---|
| `currentTurnId` | 처리 중이거나 응답을 읽는 중인 내 턴 | `tts_done`, 취소, `failed`, 읽지 않는 응답(`speak: false`) |
| `pendingTurnId` | 아직 `speaking`을 받지 못한 직전 턴. 새 턴의 `supersedes`에 반드시 넣는다 | `speaking`, `failed`, 서버의 `cancelled` |
| `playing` | 지금 읽는 중인가 | `tts_done`, 화면이 `cancelSpeech()`를 부를 때 |
| `bargeIn` | 이번 발화가 읽는 중에 시작됐는가. 새 턴의 `barge_in` | 새 턴을 보낸 뒤 |

```html
<script src="fake-bridge.js"></script>
<script>
  const API = "http://127.0.0.1:8000";
  const sessionId = crypto.randomUUID();
  let currentTurnId = null;
  let pendingTurnId = null;
  let playing = false;
  let bargeIn = false;

  const post = (path, body) =>
    fetch(API + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

  window.addEventListener("mate:bridge", (e) => {
    const event = e.detail;
    if (event.name === "speech_start") {
      bargeIn = playing; // tts_stopped가 먼저 와도 playing은 그대로다
      playing = false;
      if (currentTurnId) {
        // 소리는 이미 단말이 멈췄다. 서버 턴만 취소한다.
        post(`/v1/turns/${currentTurnId}/cancel`, {
          reason: bargeIn ? "barge_in" : "new_request",
          t_speech_start: event.t_speech_start,
        });
        currentTurnId = null; // pendingTurnId는 남긴다: 새 턴의 supersedes에 넣는다
      }
    }
    if (event.name === "tts_done" && event.turn_id === currentTurnId) {
      playing = false;
      currentTurnId = null; // 다 읽은 턴은 취소하지 않는다
    }
    if (event.name === "stt_final") {
      const turnId = crypto.randomUUID();
      // POST의 답은 202 + Turn(접수 확인)뿐이다. 응답 문장은 아래 WS로 온다.
      post("/v1/turns", {
        id: turnId,
        session_id: sessionId,
        request_id: crypto.randomUUID(),
        supersedes: pendingTurnId,
        barge_in: bargeIn,
        input_mode: "voice",
        text: event.text,
      });
      currentTurnId = pendingTurnId = turnId;
      bargeIn = false;
    }
  });

  // replay=live를 빼면 서버의 실제 이벤트가 아니라 녹화가 재생된다.
  const ws = new WebSocket(`ws://127.0.0.1:8000/v1/ws?session_id=${sessionId}&replay=live`);
  ws.onmessage = (message) => {
    const event = JSON.parse(message.data);
    if (event.type !== "turn.state") return;
    const { turn_id, state, reply } = event.data;
    if (state !== "processing" && turn_id === pendingTurnId) pendingTurnId = null;
    if (turn_id !== currentTurnId) return; // 취소했거나 지난 턴의 늦은 결과는 버린다
    if (state === "speaking" && reply.speak) {
      playing = true;
      // 서버가 소리를 만들었으면(1.5.2) 그 주소를 넘긴다. 없으면 기기 내장 TTS로 읽는다.
      const options = reply.speech_id ? { speech_url: `${API}/v1/speech/${reply.speech_id}` } : undefined;
      mateBridge.speak(reply.text, turn_id, options);
    } else if (state !== "processing") {
      currentTurnId = null;
    }
  };

  // 서버는 WS를 구독하기 전에 발행한 이벤트를 보내 주지 않으므로, 연결이 열린 뒤에 듣기를 시작한다.
  ws.onopen = () => mateBridge.startListening();
</script>
```

턴 취소는 `speech_start`에서 한다. `tts_stopped`는 `cancelSpeech()`나 `speak()`로도 오므로 끼어들기 신호로 쓰지 않는다.
`TurnCreate.barge_in`은 "발화 시작 때 재생 중이었는가"다. 끊은 녹음이 턴 없이 끝났을 때(`STT_EMPTY`·`STT_FAILED`)는 끊은 때부터 15초 안의 다음 녹음 하나도 `barge_in: true`로 보낸다(턴이 한 번이라도 갔으면 — 결과를 모르는 `UNKNOWN` 포함 — 넘기지 않고, 턴 전송·버튼/글 입력·다른 소리 재생 시작 때 지운다). 서버는 `supersedes`가 빠지면 이전 턴을 취소하지 않는다.
터치로 `cancelSpeech()`를 부를 때는 화면이 `playing`을 `false`로 바꾼다.

## 응답 문장 받기 (계약 1.1)

- `POST /v1/turns`는 202 + `Turn`만 돌려준다. 접수 확인일 뿐이고 응답 문장은 들어 있지 않다.
- 응답 문장은 WebSocket `turn.state` 이벤트(`data.state == "speaking"`)의 `data.reply`로 온다. UI는 `reply.speak`가 `true`면 `reply.text`를 `speak(reply.text, data.turn_id)`로 읽는다. `reply.speech_id`가 있으면 세 번째 인자로 `{speech_url}`을 함께 넘긴다(아래 "계약 1.5.2"의 응답 소리).
- 처리에 실패하면 `turn.state`의 `state`가 `failed`이고 `data.error`에 이유가 온다.
- WebSocket은 `/v1/ws?session_id=<세션>&replay=live`로 붙는다. `replay`를 빼면 서버의 실제 이벤트가 아니라 녹화(`demo02`)가 재생되고, 녹화의 턴 ID는 화면이 만든 ID와 다르다.
- 지금 서버는 LLM 없이 규칙 계층(`server/nlu`, 기본 설정)으로 지연 없이 응답한다: 닫힌 목록의 짧은 말("응", "아니", "여행 모드", "1번" 등)만 알아듣고, 그 밖은 "잘 못 알아들었어요. 다시 말씀해 주세요."로 되묻는다. 서버를 `STUB_MODE=1`로 띄우면 M2가 stub이라 "추천"이 들어간 발화 외에는 "잘 못 들었어요. 다시 말씀해 주세요."를 말한다. 취소한 턴에는 오지 않는다.
- 한 세션에 진행 중 여행은 1개다. 두 번째 `POST /v1/trips`는 409 `INVALID_STATE`이고, 같은 `request_id` 재전송은 기존 여행을 돌려준다. 진행 중 여행을 조회하는 API는 아직 없다.
- stub 모드에서는 `processing`→`speaking`이 약 3밀리초라, 처리 중 취소를 손으로 시험할 수 없다(취소는 테스트의 지연 주입으로 확인한다).
- 접수 단계에서 알 수 있는 오류(검증 실패, 취소된 ID, `REQUEST_ID_REUSED`)는 202 대신 `ErrorResponse`로 바로 온다.

## 본 것 보내기(`TurnCreate.observed`)

- `observed.proposal_id`에는 사용자에게 가장 최근에 보여 주거나 들려준 변경안의 ID를 넣는다.
- `speaking` 응답의 `reply.pending_question.proposal_id`가 있으면 화면은 그 변경안을 앞에 띄우고, 이후 턴의 `observed.proposal_id`에 그 ID를 넣는다.
- `observed.list_version`에는 사용자에게 가장 최근에 보여 주거나 읽어 준 후보 목록의 `list_version`을, `observed.condition_version`에는 화면이 가진 조건 원장의 `version`을 넣는다(`candidates.ready`·`condition.updated`·`RecommendResponse`에서 받은 값).
- 서버는 음성 승인을 `observed.proposal_id`가 승인 대상과 같을 때만 받는다. UI가 위 규칙을 넣기 전에는 음성 승인이 "이 코스로 확정할까요?" 재확인("화면에서 확정을 눌러 주세요"로 바뀜)만 반복되고, 터치 승인은 그대로 된다.
- 조건을 바꾼 직후에는 새 후보 목록이 `candidates.ready`로 온다. 화면은 그 목록을 보여 주고 `observed.list_version`을 새 값으로 채워야 다음 "1번"이 받아진다(조건만 바뀌고 새 목록이 오지 않으면 옛 목록의 번호 선택은 받지 않는다).
- 후보 목록의 `condition_version`(`candidates.ready`·`RecommendResponse`)이 조건 원장의 `version`(`condition.updated`)과 같을 때만 코스 짜기를 켜고, 다르면 추천 다시 받기를 보여 준다. 다른 목록으로 코스를 요청하면 `STALE_VERSION`이고 `current_version`은 지금 후보 목록의 `list_version`이다(보낸 값과 같으면 추천을 다시 받아야 한다).
- 번호 선택("1번")은 `observed.list_version`이 지금 후보 목록 버전과 같을 때만 받는다. UI가 `list_version`을 채우기 전에는 번호 선택이 "목록이 바뀌었을 수 있어요. 화면의 목록을 다시 보고 번호를 말씀해 주세요." 응답만 반복한다.
- 음성 승인은 기본 설정(`STUB_MODE` 비움, 진짜 M2)에서 동작한다. `STUB_MODE=1`이면 M2가 stub이라 "응"·"아니"가 "잘 못 들었어요"로 끝난다.

## REST 계산 실패와 조건 버튼

- REST 추천·코스 초안·되돌리기의 500 `INTERNAL`(엔진 계산 시간이 초과됐습니다)은 상태를 바꾸지 않은 실패다. 같은 `request_id`로 다시 보내도 된다.
- 화면의 HTTP 제한 시간은 서버의 REST 제한 시간(지금 1초, 진짜 M4 연결 때 3초로 늘 수 있음)보다 길게 잡는다. 서버가 먼저 답을 줘야 화면이 원인을 알 수 있다.
- 조건 버튼(`PATCH /v1/trips/{id}/conditions`)은 바뀌지 않은 값(같은 값 다시 설정, 없는 키 삭제, 빈 변경)을 보내도 서버가 무시한다. 조건 버전·열린 변경안·후보 목록이 그대로이고 `condition.updated` 이벤트도 오지 않으며, 응답은 지금 조건 원장이다.

## 계약 1.4 (모드·질문 보기·목적지)

- 모르는 이벤트 종류(WS `type`)와 질문 종류(`pending_question.kind`)는 무시한다. 1.4에서 `mode.changed` 이벤트와 질문 종류 5개(`place_confirm`, `rating`, `mode_switch`, `destination`, `condition_value`)가 늘었다.
- 목적지는 조건 PATCH로 보내지 않는다. 확정은 목적지 확정 경로(`POST /v1/trips/{id}/destination`, `query` 또는 `place_id` 중 하나)로 한다.
- 목적지의 `area`(`both`·`on_route`·`near_destination`, 보내지 않으면 `both`)는 추천을 가는 길·목적지 근처 중 어디서 찾을지이고, 음성 `set_destination`의 `area`와 같은 값이다. 확정된 `Destination`에는 서버가 `area`를 늘 채우고, `query`는 사용자가 말하거나 입력한 말 그대로다.
- 후보 카드의 `place.as_of`(정보 기준일)는 날짜 `"YYYY-MM-DD"`다.
- 여행 모드에서 나가는 모드 변경(`PUT /v1/sessions/{id}/mode`)이고 진행 중 여행이 있으면 응답 `question`과 `mode.changed`의 `announce`(문장과 `pending_question`)에 "진행 중인 여행은 그대로 둘까요?"(`mode_switch`, 보기 keep·end)가 실린다. 화면은 `announce.text`를 읽어 주고 보기 버튼을 그린다. 버튼은 터치 턴으로 보낸다: `input_mode: touch`, `choice`(보기 값), `observed.question_id`(그 질문의 ID). 다른 질문 ID나 보기에 없는 값은 받지 않는다.
- 터치 턴(보기 버튼)의 `barge_in`은 `false`로 보낸다(서버는 터치 턴에 끼어들기 재확인을 적용하지 않는다). 화면은 보기 버튼 라벨을 소리 내어 읽지 않는다.
- mode_switch 질문은 여행당 한 번이다(무응답 포함). 한 번 물은 여행은 다시 여행 모드를 나가도 질문 없이 "여행은 그대로 둘게요"만 `announce`로 실린다. 종료 재확인(끼어들기·낮은 확신도의 "여행 끝내줘")도 같은 `mode_switch` 종류로 묻지만 `question_id`가 `end_confirm:<여행ID>`로 다르다(나갈 때는 `mode_switch:<여행ID>`).
- `SessionState.pending_question`(선택 칸, 1.4 추가)은 지금 서버가 기다리는 질문이다. `GET /v1/sessions/{id}`, `PUT .../mode` 응답의 `session`, `mode.changed`의 `session`이 모두 같은 값이다. 이벤트를 놓친 뒤 다시 붙었을 때 보기 버튼을 다시 그리는 데도 쓴다. 없거나 만료됐으면 `null`.
- 호환 순서: 서버를 먼저 배포한다. 새 화면이 옛 서버에 `choice`·`observed.question_id`를 보내면 422, `PUT /v1/sessions/{id}/mode`는 404가 난다.
- 세션·모드는 실제로 동작한다. `GET /v1/sessions/{id}`는 처음 보는 세션을 `daily`(mode_version 1)로 등록해 돌려준다. `PUT /v1/sessions/{id}/mode`는 같은 모드면 아무것도 바꾸지 않고(버전·이벤트 없음), 다르면 즉시 바꿔 `mode_version`을 올리고 `mode.changed`를 보낸다. 같은 `request_id` 재전송은 처음 결과를 `replayed=true`로 돌려준다. `travel`로 가는데 진행 중 여행이 없으면 새로 시작하고, `POST /v1/trips`도 모드를 `travel`로 바꾸며, 여행을 끝내면 `travel`이던 모드는 `daily`가 된다(`care`는 그대로).
- 여행 모드가 아니면 조건 변경·추천·코스 초안·변경안 결정(승인·거절·보류)·되돌리기는 409 `INVALID_STATE`다(조회·여행 종료·영상·찜·기억은 모드와 무관). 화면은 이 버튼들을 `travel`일 때만 켠다. 음성도 같은 규칙이라 "그건 여행 모드에서 할 수 있어요. '여행 모드'라고 말해 주세요."라고 답한다.
- 모드가 바뀌면 걸려 있던 질문은 버려진다(다시 `travel`로 돌아와도 되살아나지 않는다). 열린 변경안은 닫히지 않지만 `travel`로 돌아오기 전에는 승인할 수 없다. 진행 중 여행이 있을 때 모드를 나가면 서버가 "여행은 그대로 둘까요?"(`mode_switch`)를 묻는다(위 항목. 처음 1.4를 낼 때는 `question`이 늘 비어 있었지만 지금은 실제로 건다).
- 처음 1.4를 낼 때 `POST /v1/trips/{id}/destination`은 고정 응답이었지만 지금은 실제로 동작한다: 장소를 찾으면 목적지를 조건 원장에 저장하고(`status: set`, `base_version`이 다르면 409 `STALE_VERSION`), 못 찾으면 `status: not_found`이고 함께 보낸 조건도 반영하지 않는다.

## 계약 1.5 (UI 기준본: 모드 5개·준비 질문·화면 동작·초안 고치기·주행)

- **모르는 모드·변경안 종류·후보 출처 값은 기본 모양으로 그린다.** 모드(`Mode`)는 기본 화면(홈), 변경안 `trigger`와 후보 `origin`은 기본 카드로 그린다. 1.5에서 모드 `content`·`thinq`, 변경안 `trigger` `nearby`(주행 중 근처에 찜한 곳: 들르기 = 승인, 나중에 = 거절), 후보 `origin` `discover`(목적지 없이 고른 둘러보기 추천)가 늘었다. 모르는 질문 종류·이벤트 종류는 1.4대로 무시한다.
- 모드: `daily`는 값 이름은 그대로이고 뜻이 "홈"(메이트를 고르기 전)이다. "홈으로 가줘"는 `set_mode{daily}`. `care`·`content`·`thinq`는 전환만 한다. 홈의 [여행 이어가기] = `PUT .../mode` `travel`, [여행 끝내기] = `POST /v1/trips/{id}/end`.
- 화면 동작(`ui_action`): 화면만 바꾸는 명령은 닫힌 카탈로그(`UI_ACTIONS`, 12개: `show_current_location`, `show_overview`, `pause_guidance`, `resume_guidance`, `show_all_places`, `show_recommended`, `next_recommendation`, `prev_recommendation`, `search_places`, `show_map`, `mute_voice`, `unmute_voice`)의 이름으로만 오간다.
  - 화면은 턴을 보낼 때 지금 할 수 있는 동작 이름을 `observed.ui_actions`(문자열 목록, 32개 이하, 각 40자 이하. 넘으면 422)에 넣는다. 서버는 카탈로그에 없는 이름을 거절하지 않고 버린다(버린 수만 지표에 남긴다). 그래서 새 화면이 서버보다 먼저 새 이름을 보내도 턴은 실패하지 않는다. 서버는 걸러낸 목록에 있는 동작만 통과시키고 응답 `reply.ui_action`(`{action, text}`)으로 돌려준다. 화면은 받은 `action`을 실행한다. `observed.ui_actions`를 보내지 않으면 화면 동작 발화는 "지금 화면에서는 할 수 없어요"가 된다.
  - `reply.ui_action.text`(예: `search_places`의 검색어)는 사용자가 한 말이므로 글자로만 쓴다(검색창에 넣기). 마크업이나 명령으로 해석하지 않는다.
  - 서버가 돌려주는 `reply.ui_action.action`과 음성 의도의 `action`은 카탈로그 이름만 받는다. 새 화면 버튼은 카탈로그 한 줄과 화면 처리기를 더해서 만든다(계약 변경). 카탈로그 이름은 화면 동사(`show`·`pause`·`resume`·`next`·`prev`·`search`·`mute`·`unmute`)로 시작하고 여행 상태를 가리키는 말(`trip`·`proposal`·`course`·`plan`·`stop`·`destination`)을 넣지 않는다(테스트로 고정).
  - [승인하고 출발]·[여행 끝내기] 같은 상태 버튼은 화면 동작으로 만들지 않는다. 상태를 바꾸는 버튼은 지금처럼 REST 경로나 터치 턴으로 보낸다.
  - 안내 멈춤·현 위치·전체 코스는 화면 일이라 서버 연결이 끊겨도 동작해야 한다.
- `reply.suggestions`(선택 칸): 지금 할 수 있는 말 예시 목록이다. 버튼으로 보이고, 누르면 그 글을 텍스트 턴(`input_mode: text`, `text`)으로 보낸다(음성과 같은 길).
- 준비 질문 걸기: `POST /v1/trips/{id}/ask`는 `key`(`destination`·`arrive_by`·`return_by`·`companions`·`mood`)가 있으면 그 질문 하나를 다시 걸고, `key`가 없으면 처음부터 다시 묻는다(첫 질문부터, 이미 아는 답도 다시 물어 덮어쓴다. 질문 순서는 아래 "계약 1.5.3"). 응답 `AskResult`는 읽어 줄 문장 `reply` 하나이고, 건 질문은 `reply.pending_question`에 있다. 질문 종류는 1.4의 `destination`·`condition_value`이고, 약속한 보기 값은 `unlimited`(상관없어요·제한 없음), `skip`(건너뛰기), `none`(정해진 곳 없어요)이다. 답은 1.4대로 보기 버튼(터치 턴 `choice`)이나 말로 한다.
- 조건 키 `mood`(취향: 순서를 정한다. `place_type`처럼 꼭 지키는 조건이 아니다)와 `saved_places`(`include` 찜 반영 / `exclude` 찜 없이 보기)가 늘었다. 조건 PATCH로 보낸다.
- 둘러보기 추천: 후보 `theme`(묶음 제목)과 추천 응답·`candidates.ready`의 `themes`(묶음 제목 목록, 표시 순서). 묶음 회전·이름 검색은 받은 목록 안에서 화면이 한다. 장소를 고르는 중간 상태는 화면만 갖고, 다 고르면 `POST /v1/itineraries`로 보낸다. 말로 이름을 대면 `select_candidate{names}`가 된다.
- 코스 초안 고치기: [순서 바꾸기]·경유 추가/취소는 `POST /v1/proposals/{id}/revise`(`op`: `reorder`·`add_stop`·`remove_stop`, `place_id` 또는 `rank` 중 하나. 둘 다 넣으면 422. 둘 다 없으면 `add_stop`은 첫 경유 후보를 더하고 `remove_stop`은 409)로 보낸다. 응답은 새 초안(`ProposalResult`)이다. 옛 초안은 `proposal.resolved`(`status: stale`, `replaced_by`: 새 초안 ID)로 닫히고, 옛 초안에 대한 승인은 받지 않는다. 경유 후보는 `proposal.via_options`(장소, 운전 추가 분, 귀가 예정)이다. 방문지는 최대 `MAX_STOPS`(4)곳이다(목적지 포함 `stops` 길이. 출발지·귀가는 세지 않는다).
- 출발: "다음 목적지로 출발"은 `POST /v1/trips/{id}/depart`로 보낸다. 응답 `Trip.progress`(`stop_index`: 몇 번째 방문지(0부터). 마지막 방문지를 떠난 귀가 구간은 `stops` 길이와 같다, `at_stop`: 머무는 중인가)가 진행 상태다. 지금 서버에서 진행 상태를 바꾸는 것은 출발(버튼·"출발하자" 말)뿐이고, 출발하면 떠난 방문지에 `Stop.visited`가 붙고 `at_stop`은 늘 `false`다(도착 처리는 아직 없다). 새로고침·재접속한 화면은 `GET /v1/sessions/{id}/snapshot`(1.6.4)의 `trip.progress`와 `itinerary`로 복원한다. 화면 저장소에 따로 두지 않는다.
- 시연 주입 `kind`에 `nearby`가 늘었다.
- 호환 순서: 서버를 먼저 배포한다. 새 화면이 옛 서버(1.4)에 새 모드 값·`observed.ui_actions`를 보내면 422(1.4 서버는 `observed.ui_actions`를 모르는 칸으로 거절한다), 새 경로 3개는 404가 난다. 옛 화면은 새 칸이 모두 선택 칸이라 그대로 동작한다.
- 1.5를 처음 낼 때 `ask`·`revise`·`depart`는 고정 응답이었지만 지금(1.6.0 서버)은 모두 실제로 동작한다: `POST /v1/trips/{id}/ask`는 준비 질문을 건다(1.5.3), `POST /v1/proposals/{id}/revise`는 `reorder`·`add_stop`(1.6에서 `move`·`fastest`)으로 새 초안을 열고, `POST /v1/trips/{id}/depart`는 확정 일정의 진행(`progress`)을 바꾼다. 셋 다 여행·변경안 ID를 확인한다(없는 ID 404 `NOT_FOUND`). `revise`는 `base_version`이 지금 확정 버전과 다르면 409 `STALE_VERSION`이고, `depart`는 `base_version`을 넣었을 때만 같은 검사를 한다. `revise`의 `remove_stop`만 아직 받지 않는다(409 `INVALID_STATE`). `ui_action`·`edit_plan`·`depart` 발화도 같은 연산으로 처리한다(`ui_action`은 서버 상태를 바꾸지 않고 화면에 넘긴다).

## 계약 1.5.3 (3질문 시작·후보 개수·담기 상한)

- **여행은 목적지 없이 3질문으로 시작한다.** 순서는 동행(`companions`) → 분위기(`mood`) → 귀가 시각(`return_by`)이고 서버(`app/prep.py`의 `ORDER`) 한 곳에서 정한다. 말로 여행을 시작하면("여행 모드") 응답이 첫 질문(동행)을 싣고, 버튼으로 시작한 화면은 `POST /v1/trips/{id}/ask`(`key` 없음 또는 `companions`)로 같은 질문을 건다. 답은 1.4대로 보기 버튼(터치 턴 `choice` + `observed.question_id`)이나 말로 한다. 답하면 다음 질문이 응답의 `reply.pending_question`으로 오고, 이미 아는 답(원장에 있는 키)은 건너뛴다. 세 답이 모이면 그 턴에 바로 추천하고(`candidates.ready`) 질문은 없다. 이 흐름은 도착 시각(`arrive_by`)을 묻지 않는다. 화면은 순서를 따로 갖지 않고 받은 `pending_question`만 그린다.
- 처음부터 다시(`key` 없음)는 아는 답도 다시 묻는다. 이 흐름의 질문 ID는 끝에 `:again`이 붙는다(화면은 질문 ID를 해석하지 않고 `observed.question_id`에 그대로 넣는다). 귀가 시각 답이 애매해 오전·오후를 되물으면(`ask.time_choice`) 그 질문도 흐름을 이어, 답하면 바로 추천한다.
- 목적지 우선 흐름은 그대로 남는다: 목적지 질문(`ask` `key=destination`)에 장소로 답하면 도착 시각을 묻고, 그 뒤 동행 → 분위기를 잇고 추천한다(귀가 시각은 묻지 않는다). [정해진 곳 없어요](`none`)는 3질문 흐름의 첫 질문으로 간다.
- 추천 후보 개수: `themes`가 있으면 주제당 최대 `MAX_CANDIDATES_PER_THEME`(4)곳, 한 목록 최대 `MAX_THEMED_CANDIDATES`(16)곳을 한 번에 준다. "다음 추천"은 서버에 다시 묻지 않고 화면이 받은 목록 안에서 주제를 넘긴다(쪽 나누기 칸 없음). `themes`가 없으면(목적지 흐름) 한 목록 최대 `MAX_CANDIDATES`(5)곳이다. 후보 `rank`는 목록 전체에서 1부터 이어지는 번호이고, 카드 번호와 말로 고르는 번호("2번")가 이것이다.
- 담기 상한: `POST /v1/itineraries`의 `candidate_ids`는 `MAX_STOPS`(4)곳 이하다. 목적지가 있으면 한 자리를 비워 3곳까지 고른다. 서버가 목적지를 붙이지는 않는다. 넘으면 422 `VALIDATION_ERROR`(`message`는 사람이 읽는 안내 문장)이고 아무것도 바뀌지 않는다. 화면도 담기 버튼을 그 수에서 막는다. 말로 여러 번호를 골라도 같은 규칙으로 거절한다.
- 화면 동작 문구(UI 1216: [전체 / 영상 찜 / 맞춤 추천] 탭, 주제 화살표): "그 외 장소들로 가자"·"그 외 장소 보여줘"·"전체 장소 보여줘"는 `show_all_places`([전체] 탭), "다음 추천"·"다른 추천 보여줘"는 `next_recommendation`(다음 주제)이다.
- 분위기(`mood`) 값: 새 값은 없다. 보기는 `relaxed`(휴식)·`food`(맛집)·`culture`(문화·전시)·`view`(경치) 4개와 `skip`이다(`view`도 이제 버튼이다). 화면의 "휴식"은 `relaxed`, "자연"은 `view`로 보내고, "즉흥"은 원장에 넣지 않는다(준비 질문 답이면 `skip`). 동행에 연인은 따로 없다: "연인과"는 `friends`로 보낸다. 동행(`companions`) 값은 서버가 검사하지 않는다(닫힌 목록 검사는 `mood`만 한다). 화면은 `solo`·`friends`·`family` 중 하나만 보낸다.
- 분위기 여러 개: `PATCH .../conditions`의 `mood` 값은 문자열 하나 또는 목록(1개 이상)이다. 서버는 중복을 빼고 `MOOD_VALUES` 순서(`relaxed`·`food`·`view`·`culture`)로 정렬해 저장하고, 1개짜리 목록은 문자열로 저장한다. 그래서 버튼 1개 선택과 말로 한 답이 같은 원장이 되고, 순서만 다른 재전송은 버전을 올리지 않는다. 키 하나, 버전은 한 번 오른다. 말(음성·LLM)은 지금처럼 값 하나다.
- 조건 저장 뒤 추천: `PATCH .../conditions`는 추천을 다시 계산하지 않는다. 저장한 뒤 화면이 `POST /v1/trips/{id}/recommend`(`base_version`은 응답 원장의 `version`)를 불러야 한다. `PATCH`로 저장하면(키 하나만 저장해도, 같은 값을 다시 저장해도) 그 키를 묻던 음성 질문(준비 질문 포함)은 서버가 지운다. 늦게 온 말은 그 질문의 답이 되지 않고, 그 뒤 다음 준비 질문도 추천도 이어지지 않는다(추천 호출은 화면 몫이다). 그래서 준비 질문의 보기 버튼은 `PATCH`가 아니라 터치 턴(`choice` + `observed.question_id`)으로 보내야 다음 질문·추천으로 흐름이 이어진다.
- 서버가 골라 둔 코스(`RecommendResponse.course_pick`): 추천할 때 서버가 조건 위반이 없는 후보를 취향 점수 순으로 최대 `MAX_COURSE_PICK`(3)곳 골라 ID를 준다(서버 한 곳에서 정한다. 무작위로 채우지 않는다). 모자라면 있는 만큼, 맞는 곳이 없으면 빈 목록이고 그때 화면은 코스를 만들지 않고 안내한다. 화면의 [코스 만들기]는 이 ID 그대로 기존 `POST /v1/itineraries`를 부른다(승인 흐름은 같다). 말로 "코스 만들어 줘"도 같은 후보로 같은 연산을 한다. 이 말도 번호 선택처럼 `observed.list_version`이 지금 후보 목록 버전과 같아야 하고, 없거나 다르면 "목록이 바뀌었을 수 있어요. 화면의 목록을 다시 보고 번호를 말씀해 주세요."로 답하고 코스를 만들지 않는다.
- 주제 순서: `themes` 순서는 서버 한 곳에서 정한다. 화면은 받은 순서대로 그리고 다시 정렬하지 않는다.
- 준비 질문 ID는 순서가 바뀌어도 `prep:<여행ID>:<키>` 그대로다.

## 계약 1.6 (명세 시연: 순서 옮기기·빠른 순서·경유 시간 내역·안내·시연 시계)

모두 선택 칸과 값 추가다. 옛 화면은 그대로 동작한다(모르는 값·칸은 무시).
- **초안 고치기 `POST /v1/proposals/{id}/revise`의 `op`에 `move`·`fastest`가 늘었다.** `move`는 남은 방문지 하나를 `to_rank` 자리(남은 방문지 기준 1부터)로 옮기고 그 순서 그대로 다시 계산한다. 옮길 곳은 `place_id` 또는 `rank`(남은 방문지 순번, 1부터) 중 하나이고 `to_rank`와 함께 보내야 한다(없거나 `to_rank`를 다른 op에 넣으면 422). 남은 방문지에 없는 곳·범위 밖 자리는 422 `VALIDATION_ERROR`, 남은 방문지가 둘 미만이면 409 `INVALID_STATE`다. `fastest`는 인자 없이(넣으면 422) 남은 방문지를 엔진이 고른 순서(위반이 가장 적고 귀가가 가장 이른 순서)로 다시 짠다. 결과는 다른 op처럼 다시 승인이 필요한 새 초안이고(옛 초안은 stale, `replaced_by`), 비교는 새 칸 없이 새 초안의 `diff`(`return_eta_before`·`return_eta_after`·`return_delta_min`)로 보여 준다. 숫자는 서버(M5) 값 그대로다. `diff.order_changed`가 `false`면(주로 `fastest`) 남은 방문지 순서가 그대로라는 뜻이다: 화면은 "이미 그 순서예요"처럼 지금 순서가 이미 그 순서라고 보여 준다(새 초안은 그래도 열리고 승인 질문도 같다). 남은 방문지는 초안의 `visited` 기준이다: 초안을 연 뒤 출발해 그 초안의 방문지를 다녀왔으면 409 `INVALID_STATE`다(순번이 어긋난다. 초안을 다시 만든다).
- 말로 하는 `edit_plan`에도 `move`·`fastest`·`to_rank`가 있지만 규칙 전용이다(LLM 모양에는 없다). LLM 출처의 의도가 이 값을 실으면 서버가 쓰지 않고 되묻는다(`llm_invalid_slots`). 명세 서버 2차부터 "밥 먹고 월정교부터 가면 어때?"가 `move`(월정교 → 2번째)를 낸다(명세 문장 규칙, `nlu/spec_phrases.py`).
- `ViaOption`에 `stay_min`(머무는 분)·`wait_min`(대기 분)이 늘었다(선택). `ChangeProposal.detour`(선택, `ViaOption` 모양)는 이 변경안이 더한 경유지의 시간 내역이다. 경유지를 더하지 않은 변경안이면 비어 있다.
- `ChangeProposal.advisories`(선택): 승인 전에 알리는 안내 목록(`kind`·`place_ids`·`until`·`text`·`simulated`). 위반(`violations`)이 아니고 일정을 바꾸지 않는다. 화면은 `text`를 그대로 보여 주고 숫자를 더하거나 빼지 않는다. 지금 `kind`는 `rain` 하나다(모르는 값은 무시). 명세 서버 2차부터 사용자 초안(코스 초안·고친 초안)에 서버가 채운다: 비 자료가 있는 지역 파일(`demo16-spec.json`)에서 비가 오는 동안 도착하는 야외 방문지가 있으면 `rain` 하나(`simulated=true`). 선택 칸 `note`(1.6, 서버 값)는 함께 보여 줄 짧은 단서 문장이다(지금: "날씨는 시연 예시이고, 실시간 교통은 반영하지 않았어요."). 화면은 이 문장을 코드에 두지 말고 `note`를 그대로 보여 준다(없으면 보이지 않는다). 안내는 승인 조건이 아니다: 버튼 확정(`[그래도 확정]`)은 보통 결정 그대로 지난다. 말 승인은 안내를 한 번 읽고 같은 변경안을 다시 묻는다(아래 "명세 서버 2차").
- 시연 주입 `kind`에 `clock`이 늘었다(`params.at`="HH:MM"). `DemoInjectResult.kind`·`situation.detected`의 `kind`에도 같은 값이 늘었다. 1.6.0 서버는 프로필·시계 PR부터 이렇게 받는다(그 전 서버는 422 `VALIDATION_ERROR`):
  - 멈춘 시연 시계가 있는 여행만(`TRAVEL_SIM_START` + `TRAVEL_SIM_FREEZE=1`, 시나리오 프로필 `script`·`spec`은 둘 다 켠다). 없거나 흐르는 시계면 409 `INVALID_STATE`, `params`가 `at` 하나가 아니거나 "HH:MM"이 아니면 422 `VALIDATION_ERROR`.
  - 앞으로만 간다. 지금과 같거나 이른 시각은 422 `VALIDATION_ERROR`이고 아무것도 바꾸지 않는다. 시각은 여행 날짜에 붙는다(날짜를 넘길 수 없다).
  - 다른 주입과 같은 길이다: 같은 `request_id`는 `replayed`, 계산하는 동안 승인·다른 주입은 409 `INVALID_STATE`, 옮기면 열린 변경안은 모두 stale(늦은 "응"은 승인이 아니다), 확정 코스가 있는 여행 모드의 여행 하나에만 적용(없으면 접수만).
  - 변경안을 열지 않는다. 대신 `situation.detected`(`kind=clock`, `simulated=true`, `basis_time`=옮긴 시각)와, 확정본의 시각만 다시 매긴 `itinerary.updated`를 낸다. 이 `itinerary.updated`는 **버전이 그대로**다(방문지·순서·방문 표시 그대로, 도착·출발·귀가 예정과 판정만 새 값). 화면은 같은 버전의 이벤트도 받아 그려야 한다(옛 화면 `logic.js applyItinerary`는 같은 버전을 받는다. `travel.js`는 이 이벤트로 확정 코스를 바꾸고 `GET /v1/demo/clock`을 다시 읽어 위 바 시각도 시연 시계로 바꾼다). 남은 방문지가 없으면(마지막 방문지에서 출발한 뒤) 귀가 예정은 지금 위치에서 바로 집으로 가는 값이다.
  - 기록 시각(턴·지표·조건 `updated_at`)은 실제 시각 그대로이고 조건의 `due_at`도 바뀌지 않는다. 시계를 옮긴 뒤 `GET /v1/demo/clock`이 새 시각을 준다.
- 새 읽기 `GET /v1/demo/clock?session_id=<세션 ID>` → `{now, basis_clock, frozen}`. 그 세션의 진행 중 여행이 판단에 쓰는 시각이다(`basis_clock`이 `sim`이면 시연 시계, `real`이면 서버 시각, `frozen`은 시연 시계가 멈춰 있는가). 읽기만 하고 세션·시계를 만들거나 흐르게 하지 않는다.
- 회고 질문(`rating`)은 여행 종료 뒤에 묻는다: `target_id`는 끝난 여행 ID이고, 진행 중 여행이 없어도 모드가 그대로면 유효하다. 새 질문 종류·새 의도는 없다.
- `ConditionCheck.slack_min`(1.6.2, 선택 칸): 코스(`Itinerary.checks`)의 귀가 판정(`return_by`)에만 싣는 귀가 여유(분)다. 귀가 조건 시각 − 예상 귀가(`return_eta`, 분 아래를 버린 시각)이고 양수는 여유, 음수는 늦음이다(명세 시연, 귀가 18:00: 바로 귀가 17:20 → 40, 카페 17:55 → 5 "5분 여유", 대기 25분 18:15 → -15 "15분 늦어요"). 늦었는지는 state(violated)로 판단하고 slack_min은 숫자만 쓴다. violated인데 0일 수 있다(1분 미만 늦음). `ChangeProposal.violations`의 `return_by`에도 같은 숫자가 실린다. 화면은 이 숫자를 그대로 보여 주고 시각에서 다시 빼지 않는다. 다른 조건·후보 판정·unknown 판정은 null이다. `state`·`flags`(`margin_short`)와 승인 판단은 그대로다.
- `TripSummary.later_places`·`ratings`(1.6.3, 선택 칸, 기본 빈 값): 화면이 "다음에 갈 곳"과 회고 답을 돌려받아 보여 주기만 한다(추천·일정에는 쓰지 않는다). `later_places`는 [다음에 갈게요]·"다음에 가자"로 남긴 장소의 이름 목록(저장 순서, 중복 없음)이고, `ratings`는 장소 ID(`VisitSummary.place_id`) → `again`·`good`이다(별점 숫자가 아니다. 답하지 않은 장소는 키가 없다). 회고 답은 종료 응답 뒤에 오므로 처음 종료 응답의 `ratings`는 보통 비어 있고, 최신 값은 같은 여행의 종료를 새 `request_id`로 다시 보내면(`replayed: true`) 그때의 값으로 온다(같은 `request_id` 재전송은 처음 응답 그대로). `TripSummary.reply.speech_id`는 서버 TTS가 켜져 있으면 붙고 소리가 없으면 만들기를 시작만 한다(기다리지 않는다. 받는 쪽 규칙은 `speech_id`와 같다).

### 명세 서버 2차(같은 계약 1.6, `TRAVEL_DEMO_SCENARIO=spec`)

시나리오 프로필 `spec`이 `TRAVEL_DEMO_FLOW=spec`을 함께 채운다. 이 스위치가 꺼져 있으면(프로필 없음·`script`) 아래 카페·직행·회고 흐름은 없고 예전과 같다. 날씨 안내(`advisories`)는 지역 파일 자료로만 생긴다.
- 질문은 모두 기존 종류다. 화면은 `question_id` 접두사로 보기 버튼을 고른다:

  | `question_id` | 종류 | 언제 | 보기(`choices[].value`) | 답이 하는 일 |
  |---|---|---|---|---|
  | `ask.confirm_course` | `approve_proposal` | 카페 변경안(`trigger=rest`, `detour` 있음)을 열 때 | 없음(승인 버튼) | 승인 게이트 |
  | `advisory:<변경안 ID>` | `approve_proposal` | 안내가 있는 첫 초안의 첫 말 승인 | 없음 | 승인 게이트(같은 변경안) |
  | `direct:<여행 ID>` | `other` | 카페 안을 말로 거절한 뒤("바로 돌아갈까요?") | `direct`(직행 경로 확정)·`cancel`(취소) | 아무것도 바꾸지 않는다 |
  | `rating:<여행 ID>` | `rating` | 여행 종료 뒤(말·버튼 모두, 들른 곳이 있을 때) | `again:<place_id>`(또 가고 싶어요)·`good:<place_id>`(좋았어요)·`skip`(나중에 할게요) | 끝난 여행에 저장만 한다 |

- 카페: 말("커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?")과 주입 `kind=rest`가 같은 M5 계산으로 `trigger=rest` 변경안을 연다. `detour`에 카페 이동 분(`extra_drive_min`)·머무는 분·대기 분과 들렀을 때 귀가 예정이 있고, `diff.return_eta_before`가 바로 갈 때 귀가 예정이다. 주입 `params.wait_min`(0~240)으로 대기 분을 바꾸면 앞 안은 stale이 되고 새 안이 열린다(`proposal.open`의 `announce`가 `rest.wait_changed` "지금은 카페에서 25분을 기다려야 해요. 그러면 오후 6시 15분 도착이에요."). 대기 값 없는 주입의 `announce`는 `rest.offer.announce`("돌아가는 길에 보문호반길에 들르면 오후 5시 55분에 도착해요.")다. 주입은 세션 질문을 걸지 않으므로 두 문장 모두 묻지 않는다: 새 안을 보고 한 "응"은 확정이 아니라 한 번 더 확인("귀가 시각을 넘겨요. 그래도 이 코스로 확정할까요?")으로 가고, 그다음 "응"이 승인이다. 카페를 말로 거절하면 그 카페는 서버 안 "다음에 갈 곳"으로 남는다(화면 버튼 거절은 남기지 않는다).
- 응답 문장의 시각·분은 모두 변경안의 서버 값이다. 화면도 더하거나 빼지 않는다.
- 회고(여행 종료):
  - `TripSummary.reply`(1.6, 선택 칸)는 종료와 함께 서버가 건 질문과 그 문장이다. 버튼 종료(`POST /v1/trips/{id}/end`)도 말 종료와 같은 문장(`ack.end_trip.rating`, "여행을 마칠게요. 오늘 들른 곳 중에 어디가 제일 좋았어요?")과 같은 `pending_question`을 받는다. 화면은 `reply.text`를 읽어 주고 `reply.pending_question.choices`로 보기를 그린다. 질문을 걸지 않은 종료(스위치 꺼짐·들른 곳 없음)면 null이다. 같은 `request_id`로 다시 보낸 종료는 처음 `reply`를 그대로 돌려준다(`replayed=true`, 질문을 다시 걸지 않는다). 다른 요청으로 이미 끝난 여행을 다시 끝내면(`replayed=true`) null이다.
  - 보기는 늘 `skip`("나중에 할게요")으로 끝난다. 화면은 이 보기로 언제든 닫을 수 있다(질문 수명 60초를 기다리지 않는다).
  - 질문 제목과 말 답 규칙이 같다. 장소 이름("월정교", "월정교 좋았어", "월정교가 제일 좋았어")은 `good`, "다음엔 … 가 보고 싶어"는 `again`, "나중에 할게요"는 `skip`이다. 점수("3점")는 보기가 아니라 저장하지 않는다.
  - 저장했을 때만 "기억해 둘게요."(`answer.rating`)이다. `skip`은 "알겠어요. 다음에 들려주세요."(`answer.rating.skip`)이고 아무것도 저장하지 않는다. 질문이 지나간 뒤의 답, 다른 질문(`question_id`가 다른 보기)의 답, 보기에 없는 말은 저장하지 않고 "기억해 둘게요"를 말하지 않는다. 같은 답이 두 번 와도 한 번만 저장한다.
  - 스위치가 켜져 있으면 `TripSummary.visits`는 확정 코스에서 실제로 들른 곳(코스 순서, 도착·출발은 확정 일정의 예정 시각)이다. 화면은 "오늘 들른 곳"을 이 목록으로 그린다. `memory_id`는 "visit-<여행 ID>-<순번>" 이름만 있고 기억 레코드는 아직 없다.
  - `DecisionResult.reply`(1.6.1, 선택 칸): 스위치가 켜져 있을 때 열린 카페 변경안을 버튼으로 거절하면(`POST /v1/proposals/{id}/decision` `reject`, 화면 [다음에 갈게요]) 말 "호숫가는 다음에 가자"와 같은 일(거절 + 다음에 갈 곳 저장 + 직행 확인 질문 `direct:<여행>`)을 하고, 같은 문장(`rest.later`, "…은 다음에 갈 곳으로 남겨 둘게요. 바로 돌아갈까요?")과 질문을 `reply`에 싣는다. 화면은 정해진 문장을 글 턴으로 보내지 않고 이 거절 하나로 끝낸다(web/demo [다음에 갈게요]·[바로 귀가]). `reply.speech_id`는 그 문장의 미리 만든 소리가 서버 TTS 캐시에 있을 때만 붙고, 없으면 null이라 단말 TTS로 `text`를 읽는다. 다른 변경안이 아직 열려 있으면 말과 같이 직행 질문을 걸지 않고 질문 없는 문장(`rest.later.noq`, "…은 다음에 갈 곳으로 남겨 둘게요.")과 `pending_question: null`을 싣는다(거절·저장은 한다). 그 밖의 결정이면 null이고, 재전송 규칙은 `TripSummary.reply`와 같다.

## 계약 1.6.4 (새로고침 복구 스냅샷)

- `GET /v1/sessions/{id}/snapshot` → `SessionSnapshot`(새 경로·새 모델, 기존 응답은 그대로). 새로고침·재접속한 화면은 이것 하나로 지금 상태를 받아 **통째로 교체**한다. 지난 이벤트는 다시 보내지 않는다.
- 칸: `session`(GET 세션과 같은 값), `trip`(진행 중 여행. 진행 상태 `progress`와 버전들), `ledger`(조건 원장), `itinerary`(확정 일정, 확정본이 없으면 `null`), `open_proposals`(열린 변경안, 연 순서), `candidates`(최신 후보 목록), `clock`(`GET /v1/demo/clock`과 같은 값), `seq`(이 상태까지 반영된 이 세션의 마지막 WS 이벤트 순번, 없으면 0). 진행 중 여행이 없으면 `trip`·`ledger`·`itinerary`는 `null`, 목록은 빈 목록이다.
- 순서: WS에 먼저 붙고 스냅샷을 읽은 뒤, `seq`가 스냅샷의 `seq` 이하인 이벤트는 버린다. 스냅샷에 든 반영의 이벤트는 모두 그 `seq` 이하다(서버가 같은 잠금 안에서 읽는다).
- 읽기는 아무것도 바꾸지 않는다: 질문을 다시 걸거나 유효 시간(60초)을 늘리지 않고, 확정 일정·변경안·후보도 그대로다. 처음 보는 세션은 GET 세션처럼 `daily`로 등록한다.
- `session.pending_question`은 GET 세션과 같은 규칙이다(60초 그대로. 직행·회고 질문의 버튼이 60초를 보지 않는 예외는 버튼 턴에만 있다). 화면은 이 질문의 보기 버튼을 다시 그리되 **문장을 다시 읽어 주지 않는다**(스냅샷에는 소리 `speech_id`가 없다).
- 승인·거절은 지금처럼 `open_proposals`의 변경안 ID와 `base_version`으로 보낸다(승인 게이트는 그대로).
- 호환: 새 경로라 옛 화면은 영향이 없다. 새 화면이 옛 서버에 부르면 404다.
- 화면 연결은 아직 하지 않았다(12/22 발표 뒤 별도 PR). 그 PR이 지킬 것:
  1. WS를 먼저 붙이고 그다음 스냅샷을 읽는다(반대 순서면 그 사이 이벤트를 놓친다).
  2. 이벤트를 버리는 기준은 화면이 기억하던 seq가 아니라 **스냅샷의 `seq`**다. 서버가 다시 시작하면 seq가 0부터 다시 센다.
  3. sessionStorage에 저장해 되살리던 질문 복원은 없앤다(질문은 스냅샷의 `session.pending_question`만 쓴다).
- 한계: 추천 응답의 `course_pick`·`themes`·`shortage`는 서버에 저장하지 않아 스냅샷에 없다. 화면이 새로고침 뒤 주제 순서·코스 후보를 다시 그리려면 선택 칸으로 더해야 한다(계약 추가). 끝난 여행의 요약(`TripSummary`)도 스냅샷에 없다(진행 중 여행만 싣는다).

## 계약 1.6.5 (여행 시작 때 출발 지역 고르기)

- `POST /v1/trips` 본문 `TripCreate`에 선택 칸 `start`(문자열, 1~40자)를 더했다. 지역 파일이 아는 목적지 이름(예: `"양양"`, `places216.json`의 지역 36곳)이면 그 지역 점에서 출발하고 그리로 돌아온다(추천·코스·귀가 예정 계산). 칸이 없으면 지금처럼 지역 파일의 집(태화강역)이다.
- 모르는 이름은 `422 VALIDATION_ERROR`(여행을 만들지 않는다). 같은 `request_id` 재전송은 같은 여행을 돌려준다(멱등 그대로).
- 응답(`Trip`)과 이벤트는 바뀌지 않는다. 출발 지역은 서버의 엔진 문맥에만 있고 저장된 여행 모양에는 없다.
- 모드 바꾸기(`PUT /v1/sessions/{id}/mode`)·말("여행 모드 시작")로 시작한 여행은 지금처럼 집에서 출발한다(이번에 칸을 더하지 않았다).
- 호환: 선택 칸이라 옛 화면은 영향이 없다. 시연 설정(spec·demo16)은 칸을 보내지 않으므로 결과가 그대로다.
- 주의: spec 프로필에서도 `start`(예: `"경주"`)를 보내면 200이고 출발·귀가 점이 옮겨져 시연 숫자가 달라진다. 출발 지역을 고르는 화면을 만들 때 spec에서는 이 칸을 보내지 않는다.
- 출발 지역은 여행을 만들 때만 정한다. 여행 문맥이 이미 있으면(첫 계산 뒤) 서버가 바꾸지 않는다(여행 도중 위치가 승인 없이 바뀌지 않게).

## 계약 1.6.6 (지역 우선 추천과 먼 곳 안내)

- `Candidate`에 선택 칸 `notice`(문자열, 80자 이하)를 더했다. 카드에 작게 보일 쉬운 말 한 줄이다. 지금 나오는 값은 `"이동이 길어 귀가가 늦어질 수 있어요."` 하나다. 고른 지역 밖 장소이거나, 그곳에 들렀다 돌아오면 귀가 조건을 넘기는(귀가 판정 `violated`) 후보에 붙는다. 값이 있으면 카드에 그대로 보여 주고, 없으면 아무것도 그리지 않는다.
- 지역 우선 추천을 켠 지역 파일(`places216.json`의 `"region_first": true`)에서만 채운다. 다른 파일(demo16·demo16-spec·places64)은 늘 비어 있다.
- 지역 우선 추천: 목적지로 지역(예: "양양")을 주거나, 여행을 시작할 때 `start`(1.6.5)로 지역을 고르면 그 지역의 찜만 추천에 넣는다. 목적지 목록에서는 그 지역 장소가 앞에 온다(`rank`도 그 순서로 1부터). 목적지가 지역이고 범위를 말하지 않았으면(기본 `both`) 목적지 주변만 찾는다. 둘러보기(주제 묶음)는 묶음 순서를 지키려고 옮기지 않는다.
- 다음 날 귀가: 같은 파일에서 귀가 판정 문장(`ConditionCheck.evidence`)의 예상 귀가가 다음 날이면 `"예상 귀가 다음 날 06:21, …"`처럼 적는다(이틀 뒤부터 "N일 뒤"). 모양은 그대로이고 문장만 바뀐다. 시연 설정의 문장은 그대로다.
- 호환: 선택 칸이라 옛 화면은 영향이 없다.

## 계약 1.6.7 (장소 검색과 검색으로 고른 곳 담기)

- 새 경로 `GET /v1/places/search?q=<1~40자>&limit=<1~50, 기본 20>` → `PlaceSearchResult { query, hits: PlaceSearchHit[] }`. 읽기만 한다(세션·여행 없이 부를 수 있다).
- 지금 서버가 읽는 지역 파일 안에서만 찾는다(`places216.json`이면 216곳 전체, 외부 API 없음). `q`가 지역 이름과 같으면(예: `"양양"`) 그 지역 장소 전부(찜 먼저). 아니면 이름·업종·태그·주소·지역에 `q`가 든 곳(이름이 `q`로 시작하는 곳, 찜, 이름 순). 없으면 `hits`는 빈 목록(200). 빈 검색어는 422.
- `PlaceSearchHit`: `place_id`, `place`(추천 후보와 같은 `PlaceSummary`), `photo`(올린 사진 파일 이름, 예: `"P433.jpg"`, `web/demo/assets/places/` 아래. 없으면 비움), `saved`(찜인가), `addable`(위치가 있어 코스에 넣을 수 있는가).
- 담기: 코스 초안은 지금처럼 추천 목록의 후보 ID로만 만든다. 화면은 고른 곳의 지역을 목적지로 정하고(`POST /destination`) 추천을 다시 받을 때 `RecommendRequest.include_place_ids`(새 선택 칸, 4곳 이하)에 고른 place_id를 넣는다. 서버는 그곳을 찜처럼 추천에 넣고 목적지 목록에서 맨 앞에 둔다. 그 목록의 후보 ID로 `POST /v1/itineraries`를 보낸다. 승인 게이트·코스 만들기는 그대로다. 지역 파일에 없는 ID는 무시한다.
- 출발 지역: 화면이 고른 지역을 여행을 시작할 때 `POST /v1/trips`의 `start`(1.6.5)로 보낸다. 이미 시작한 여행의 출발 지역은 바꾸지 않는다.
- 호환: 새 경로와 선택 칸이라 옛 화면은 영향이 없다.

## 계약 1.6.8 (장소 요약에 주소·지역 이름)

- `PlaceSummary`(후보 카드·검색 카드의 장소 요약)에 선택 칸 `address`(주소)와 `region`(지역 이름, 예: `"경주"`)을 더했다. 장소 파일의 `provenance.address`·`provenance.region`을 그대로 쓰고, `region`이 파일에 없으면 주소에서 시·군 이름 하나를 뽑는다(`"경상북도 경주시 …"` → `"경주"`, 뽑기 어렵거나 주소가 없으면 비움). 화면 장소 검색이 지역 이름("경주", "경상북도")으로도 찾는 데 쓴다.
- 호환: 선택 칸이라 옛 화면은 영향이 없다. 이 칸을 쓰지 않는 시연(spec·demo16)의 결과·숫자·승인 절차는 그대로다. 번호는 #152의 1.6.6·1.6.7 다음으로 잡았다.

## 계약 1.6.9 (주행 시연: 출발 시각, 상황 주입 대상 여행)

- `TripCreate.departure`(선택, `"HH:MM"`): 주면 그 여행의 시연 시계를 시연 날짜의 그 시각으로 두고 시작한다. 시연 시계(`TRAVEL_SIM_START`)가 없는 서버면 `VALIDATION_ERROR`. 출발 지역 `start`(1.6.5)와 함께 쓸 수 있다.
- `DemoInject.trip_id`(선택): 주면 그 여행에만 상황을 넣는다. 모르는 여행이면 `NOT_FOUND`. 없으면 지금처럼 확정 코스가 있는 진행 중 여행 하나를 서버가 고른다.
- `kind=clock`의 `params`에 주행 시연 값 `leg`·`fraction`·`lat`·`lng`·`roads`를 더 줄 수 있다(planner/demo_clock.py). `params`는 자유 칸이라 계약 모양은 그대로다. 지역 파일 공급자에서만 동작하고, 아니면 `INVALID_STATE`.
- 호환: 모두 선택 칸이라 옛 화면·대본 호출은 그대로다. 팀원 브랜치 `codex/travel-mate-demo`(주행 시연)를 합치며 더했다.

## 이벤트 순서도

보통 흐름:

```mermaid
sequenceDiagram
  participant U as 사용자
  participant B as 브리지(M1)
  participant UI as 화면
  participant S as 서버(M6)
  UI->>B: startListening()
  U->>B: 말하기
  B-->>UI: speech_start
  B-->>UI: stt_partial (0번 이상)
  B-->>UI: stt_final
  UI->>S: POST /v1/turns
  S-->>UI: 202 + Turn (접수 확인)
  S-->>UI: WS turn.state (processing)
  S-->>UI: WS turn.state (speaking, reply)
  UI->>B: speak(reply.text, turn_id)
  B-->>UI: tts_done
```

끼어들기(K-03, 순서 고정):

```mermaid
sequenceDiagram
  participant U as 사용자
  participant B as 브리지(M1)
  participant UI as 화면
  participant S as 서버(M6)
  S-->>UI: WS turn.state (turn-1, speaking, reply)
  UI->>B: speak(reply.text, turn-1)
  U->>B: 재생 중에 말하기
  Note over B: 서버를 기다리지 않고 재생 중지
  B-->>UI: tts_stopped (turn-1, t_stopped)
  B-->>UI: speech_start (t_speech_start)
  UI->>S: POST /v1/turns/turn-1/cancel
  S->>S: cancelled 표시, 늦은 결과 버림
  B-->>UI: stt_partial (0번 이상)
  B-->>UI: stt_final
  UI->>S: POST /v1/turns (새 턴, supersedes·barge_in)
  S-->>UI: 202 + Turn (접수 확인)
  S-->>UI: WS turn.state (새 턴, speaking, reply)
  UI->>B: speak(reply.text, 새 턴 ID)
```

## 가짜 브리지로 확인하기

`fake-bridge.js`를 넣은 페이지의 콘솔에서 쓴다.

```js
addEventListener("mate:bridge", (e) => console.log(e.detail.name, e.detail));
mateBridge.speak("이 문장은 재생 시간이 몇 초 정도 걸리는 긴 안내 문장입니다", "turn-1");
fakeBridge.say("아니 카페 말고 전시로"); // 재생 중 입력 → tts_stopped, speech_start, stt_partial, stt_final
fakeBridge.wake();                      // mate:wake
fakeBridge.fail("MIC_DENIED");          // error
```

- 재생 시간은 글자당 150ms다.
- 가짜 `pickVideo()`는 브라우저 제한 때문에 버튼 클릭 같은 사용자 동작 안에서 불러야 파일 창이 열린다.
- `say()`는 듣는 중이거나 재생 중일 때만 받는다. 아니면 `false`.
- 이미 `window.mateBridge`가 있으면(Android) 가짜는 설치되지 않는다.
- 자동 테스트: `node --test contracts/fake-bridge.test.js`

가짜와 실제의 차이: 음성 인식·반향 제거·지연이 없다. 끼어들기 p95는 실제 단말에서만 잴 수 있다.

## 계약 1.5.2 (서버 STT, 응답 소리)

모두 선택 인자·선택 필드라 옛 화면은 그대로 동작한다. 배포 순서는 서버 먼저, 그다음 셸, 마지막 화면이다.

- **`startListening({stt_url})`**
  - `stt_url`은 전체 주소다. 화면이 API 주소 + `/v1/sessions/{session_id}/stt`로 만들어 넘긴다.
  - `stt_url`이 있으면 셸은 `startListening`부터 `stopListening`까지 녹음한다(WAV PCM 16bit, 16kHz, 모노).
  - 자동 종료: 녹음이 15초가 되면 `stopListening()`을 기다리지 않고 셸이 스스로 끝내고 올린다. 서버는 512KB(15초 분량)를 넘는 녹음을 422로 거절한다.
  - 누르고 있기와 한 번 눌러 시작·끝 중 어느 방식인지는 화면이 정한다.
  - 녹음은 그 `stt_url`로 그대로 올린다(`POST`, `Content-Type: audio/wav`).
  - `stt_url`이 없으면 지금처럼 단말 STT로 듣는다.
- **이벤트 순서(서버 STT)**: 끼어들기 순서는 그대로다.
  - 녹음을 시작할 때 재생 중인 TTS를 먼저 멈추고 `speech_start`를 낸다. `t_speech_start`는 녹음 시작 시각이다.
  - `stt_partial`은 오지 않는다.
  - `stt_final`의 `t_speech_end`는 녹음이 끝난 시각이다(서버 답이 온 시각이 아니다).
- **결과**(`SttResult {status, text, stt_id, error_code, say}`): 서버는 받아쓰기 결과를 늘 200으로 돌려준다(`ok`·`noisy`·`empty`·`failed`). 0.3초보다 짧은 녹음은 `empty`다.
  - `ok`면 셸은 `stt_final {text, stt_id}`를 보낸다. 화면은 평소처럼 `POST /v1/turns`(input_mode `voice`)를 보내고 `stt_id`를 함께 넣는다. `stt_id`는 voice 턴에만 넣는다(아니면 422).
  - 서버는 `stt_id`가 그 세션의 것이고 60초 안에 처음 쓰일 때 턴과 잇고, 그때는 서버가 받아쓴 글로 턴을 처리한다. `stt_id`가 없거나 만료됐거나 이미 썼으면 예전처럼 `text`로 처리한다.
  - `ok`가 아니면 셸은 `error {error_code, say}`(SttResult 값 그대로)를 보낸다. 화면은 턴을 만들지 않는다.
- **`error.say`**: 서버가 만든 짧은 안내 문장이다(예: "다시 말씀해 주세요", "주변이 시끄러워요, 화면으로 눌러 주세요").
  - 서버 STT 결과(`ok`가 아닌 `SttResult`)에서 온 `error`에만 있다. 셸 쪽 실패와 셸 자체 오류에는 없다.
  - 화면은 `say`가 있으면 그 문장을, 없으면 화면의 기본 문장 하나를 보이거나 읽는다.
- **셸 쪽 실패**: 아래 경우 셸은 `say` 없이 `error {error_code: "STT_FAILED"}`를 낸다. 서버 결과의 `STT_FAILED`와 코드가 같고, `say`가 없는 것으로 구분한다.
  - 네트워크 실패, 200이 아닌 응답(422 포함), 시간 초과, 깨진 응답.
  - 시간 초과: 올리기 시작부터 응답까지 4초(셸 권장 값). 서버의 받아쓰기 호출 제한 시간 3초(`STT_TIMEOUT_S` 기본값)보다 길다.
  - 수요일까지 단말 STT로 자동 전환하지 않는다. 화면이 다음에 `stt_url` 없이 `startListening()`을 부르면 단말 STT다.

  | error_code | 뜻 | 화면 |
  |---|---|---|
  | `STT_NOISY` | 시끄러워 음성으로 판정하지 않음 | 터치로 안내 |
  | `STT_EMPTY` | 처음 빈 결과 | "다시 말씀해 주세요" |
  | `STT_USE_TOUCH` | 연속 빈 결과 | 터치로 안내 |
  | `STT_FAILED` | 서버 받아쓰기 실패(꺼짐·시간 초과·외부 오류·하루 한도). 셸 쪽 실패도 같은 코드(`say` 없음) | 셸은 단말 STT로 돌아갈 수 있다 |

  - 서버 STT 구현 전에는 늘 `failed` + `STT_FAILED`다.
- **응답 소리: `speak(text, turn_id, {speech_url})`**
  - `TurnReply.speech_id`는 서버가 응답 문장의 소리를 만들어 두었을 때만 있다. `TurnReply`는 `turn.state`(`speaking`)의 `reply`, `mode.changed`의 `announce`, `POST /v1/trips/{id}/ask`의 응답에 온다.
  - **`speech_id`가 있을 때**: 화면이 API 주소 + `/v1/speech/{speech_id}`로 `speech_url`을 만들어 `speak(text, turn_id, {speech_url})`로 넘긴다. 셸은 그 주소에서 소리를 받아 응답의 Content-Type대로 재생한다(지금 선언은 `audio/mpeg`). 404거나 받지 못하면 기기 내장 TTS로 `text`를 읽는다.
  - **`speech_id`가 없을 때(null)**: 화면은 지금처럼 `speak(text, turn_id)`를 부르고, 셸은 기기 내장 TTS로 `text`를 읽는다.
- **`GET /v1/speech/{speech_id}`**
  - 200: 소리 바이트, `Content-Type: audio/mpeg`. 응답이 여러 문장이면 문장 소리를 이어 붙인 하나다. 아직 만드는 중이면 서버가 최대 3.5초 기다렸다가 낸다.
  - 404 `NOT_FOUND`(`ErrorResponse`): 서버 TTS가 꺼져 있을 때(`TTS_ENGINE` 비움, 기본), 기다리는 3.5초 안에 만들지 못했거나 만들기에 실패한 소리, 모르는 ID, 캐시에서 밀려났거나 서버가 다시 시작해 없어진 소리. 소리는 서버 메모리에만 있으므로 화면은 `speech_id`를 받으면 바로 넘긴다.
  - 서버 TTS가 꺼져 있으면 `speech_id`는 늘 null이다. 켜져 있으면 턴은 소리를 기다리지 않고 `speech_id`를 싣는다(아직 만드는 중일 수 있다). 하루 한도·글자 상한에 걸리면 null이다. 소리 받기 시간 초과가 연달아 난 뒤 30초 동안은 캐시에 다 있는 응답에만 싣고 나머지는 null이다(시간 초과 쉼). `mode.changed`의 `announce`는 만들기를 시작하지 않으므로 소리가 캐시에 없으면 null이다. 소리는 늘 그 응답의 `text` 그대로다(들리는 문장 = 실린 질문). 설계: `docs/iaynu/tts-server-design.md`.
  - **클라이언트 의무**: ① 소리 받기(`GET /v1/speech/{speech_id}`)의 제한 시간은 서버가 기다리는 최대 3.5초(`TTS_GET_WAIT_S` 상한)보다 길게 둔다(Android 셸 4초). 짧으면 서버가 소리를 내기 전에 끊는다. ② `speech_id`가 있어도 소리가 아직 없을 수 있다(만드는 중이거나 실패). 404·시간 초과·받기 실패는 모두 기기 내장 TTS로 `text`를 읽는다.
- 서버는 오디오와 받아쓴 글을 저장하거나 로그에 남기지 않는다(설계: `docs/iaynu/stt-server-design.md`).

## 확인 필요

- `pickVideo()`의 반환 모양과 업로드 주체·API
- `error_code` 목록(서버 STT 코드 4개는 1.5.2에서 정했다. 셸 자체 코드는 아직 임시)
- `stt_final` 뒤에도 계속 듣는지(가짜는 `stopListening()` 전까지 계속 듣는다)
