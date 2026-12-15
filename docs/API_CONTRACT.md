# API 및 팀 연동 명세

## Phase 1 API

| 요청 | 성공 | 응답 |
| --- | --- | --- |
| `GET /api/health` | `200` | 키 설정 여부, 모델, 호출어, 호출어 사용 가능 여부 및 `agent_mode` |
| `POST /api/realtime/session` | `201` | `application/sdp` 형식의 WebRTC answer |

`api_key_configured`는 FastAPI가 비어 있지 않은 키를 읽었다는 뜻입니다. 키의 유효성은 실제 세션 생성 시 확인합니다. POST 본문은 브라우저의 `RTCPeerConnection.createOffer()`로 생성한 오디오 SDP이며 요청 헤더는 `Content-Type: application/sdp`입니다. FastAPI는 해당 SDP와 서버 설정을 OpenAI Realtime GA의 `/v1/realtime/calls`로 전달합니다. 개발 서버는 루프백 주소에 바인딩합니다. 팀 데모를 공유 환경에 배포할 때 세션 생성에 사용자 인증과 요청 한도를 적용합니다. [OpenAI Create call](https://developers.openai.com/api/reference/resources/realtime/subresources/calls/methods/create/)

| 상태 | 의미 |
| --- | --- |
| `400`, `413`, `415` | SDP 누락·형식 오류, 128 KiB 상한 초과, 콘텐츠 타입 오류 |
| `429` | OpenAI 요청 한도 또는 사용 한도 |
| `502` | OpenAI 키·권한 문제, 상위 서비스 연결 또는 세션 생성 실패 |
| `503` | `OPENAI_API_KEY`가 비어 있음 |
| `504` | OpenAI 연결 시간 초과 |

API 오류는 한국어 `{"detail": "…"}`로 반환합니다. 브라우저의 WebRTC 데이터 채널은 `input_audio_buffer.speech_started`, `input_audio_buffer.speech_stopped`, `conversation.item.input_audio_transcription.*`, `response.output_audio_transcript.*`, `response.done`, `output_audio_buffer.*`를 사용합니다. `response.done` 뒤에도 오디오가 재생될 수 있어 종료 표시는 재생 버퍼 이벤트에 맞춥니다. [OpenAI Realtime 서버 이벤트](https://developers.openai.com/api/reference/resources/realtime/server-events)

## Phase 2 로컬 호출어

`WS /api/wake/listen`은 루프백 접속과 로컬 브라우저 Origin을 검사합니다. 성공하면 `{"type":"ready"}`를 보냅니다. 클라이언트는 16 kHz 단일 채널 signed PCM16 little-endian 바이너리를 40 ms 단위로 전송합니다. 모델을 시작할 수 없으면 `{"type":"error","detail":"…"}`를 전송하고 연결을 닫습니다.

호출어가 발화 앞에 나타나면 `{"type":"detected","audio":"…"}`를 반환한 뒤 연결을 닫습니다. 호출어만 말한 경우 `audio`는 빈 문자열입니다. 명령을 함께 말한 경우 호출어를 포함한 발화 클립이 Base64 PCM으로 들어갑니다. 브라우저가 새 Realtime 세션에서 클립을 WebRTC 오디오로 재생하고 라이브 마이크로 전환합니다. 대기 오디오와 불일치 발화는 로컬에서 처리하고 기록이나 원격 요청에 사용하지 않습니다.

## Phase 3 Function Calling

FastAPI는 Realtime 통화 생성 응답의 `Location` 헤더에서 호출 ID를 읽어 서버용 WebSocket을 연결합니다. 브라우저는 WebRTC 미디어와 대화 이벤트를 받고 서버가 모의 도구를 실행합니다. 서버가 연결되면 SDP 응답에 `X-Jarvis-Agent-Session` 헤더로 로컬 세션 핸들을 반환합니다. 클라이언트는 종료 시 `DELETE /api/realtime/session/{token}`을 호출합니다. 모의 도구 연결에 실패하면 기본 음성 세션을 열고 연결 실패를 콘솔에 표시합니다. [OpenAI 서버 제어](https://developers.openai.com/api/docs/guides/voice-server-controls?api=realtime&voice-api=realtime)

Agent 세션에서는 VAD가 발화를 감지하면 서버가 응답 생성을 시작합니다. 직전 장소 목록 또는 선택 장소가 있을 때 전사 결과를 최대 3초 기다려 “첫 번째”, “그 카페”를 장소 ID와 연결합니다. `GET /api/realtime/session/{token}`으로 연결 여부를 확인하며, 연결이 끝났으면 기본 음성 대화로 돌아갑니다.

| 도구 | 입력 | 출력 데이터 |
| --- | --- | --- |
| `get_current_location` | 없음 | 좌표 `lat`, `lng`, `accuracy_m`, `measured_at` |
| `get_saved_places` | 선택 `region`, `category` | `places[]` |
| `save_place` | `place_id` | 저장된 `place` |
| `analyze_video` | `video_id` (`demo_gangneung`), 선택 `timestamp_sec` | `places[]`와 영상 속 시작·종료 지점 |
| `search_nearby_places` | `lat`, `lng`, `radius_m`, 선택 `category` | `places[]`, 장소별 `distance_m` |
| `get_place_details` | `place_id` | 장소와 `parking_available`, `opening_hours` |
| `create_travel_route` | `destination_place_id`, 선택 `origin`, `waypoint_ids[]` | 승인할 경로와 경유지, 모의 거리·소요 시간 |
| `add_waypoint` | `place_id`, 선택 `route_id` | 승인할 경로와 변경된 경유지 |
| `remove_waypoint` | `place_id`, 선택 `route_id` | 승인할 경로와 변경된 경유지 |
| `get_travel_schedule` | 선택 `date` (YYYY-MM-DD) | `items[]`, `route`, `waypoints[]` |
| `get_pending_messages` | 없음 | `messages[]` |
| `confirm_pending_action` | `action_id` | 적용한 변경 및 아직 확인이 필요한 경우의 오류 |
| `cancel_pending_action` | `action_id` | 취소된 변경의 요약 |

Pydantic에서 입력을 검증합니다. 공통 응답은 `ok`, `mode: "mock"`, `status`, `data`, `error_code`입니다. 변경 제안은 `status: "confirmation_required"`와 `data.action_id`, `data.summary`를 반환합니다. FastAPI에서 다음 별도 음성 발화가 명시적 승인인지 확인한 뒤 같은 ID의 변경을 적용합니다. 확인 대기 시간은 60초입니다. 처리한 `call_id`는 같은 세션에서 중복 실행하지 않습니다.

장소 공통 필드는 `place_id`, `name`, `region`, `category`, `lat`, `lng`입니다. Realtime 대화와 서버의 선택된 장소, 모의 경로, 승인 대기 작업은 한 음성 세션 동안 유지됩니다. 새 음성 세션은 데모 초기 상태에서 시작합니다. [OpenAI 함수 도구 결과 처리](https://developers.openai.com/api/docs/guides/realtime-conversations#function-calling)

## Phase 4 외부 이벤트

콘솔은 탭마다 이벤트 채널 UUID를 만들고 **능동 알림 켜기**를 눌렀을 때 스트림을 연결합니다. 음성 세션 생성 시 `X-Jarvis-Event-Channel`로 같은 UUID를 전달합니다.

| 요청 | 동작 |
| --- | --- |
| `GET /api/events/{channel}/stream` | SSE로 `pending`, `next_event_id`, 최근 처리 이력을 받습니다. 처음 연결하면 채널을 만듭니다. |
| `POST /api/events/{channel}` | 아래 이벤트를 큐에 등록합니다. 응답 상태는 `queued`, `duplicate`, `expired`, `full` 중 하나입니다. |
| `POST /api/events/{channel}/location` | `{"lat":37.7748,"lng":128.9449}` 같은 위치를 받아 저장 장소와 목적지 거리를 계산합니다. |
| `POST /api/realtime/session/{token}/notify?event_id=…` | 콘솔이 청취 대기 상태에서 요청합니다. 안내 접수는 `202`, 아직 알릴 수 없거나 선택할 순서가 다른 경우는 `409`입니다. |

위 경로는 로컬 개발용입니다. 브라우저의 큐 상태는 SSE로 전달하고, 음성은 기존 Realtime 세션의 WebRTC 트랙으로 전달합니다. 시연 이벤트와 여행 도구에는 모의 데이터를 사용합니다.

```json
{
  "event_id": "evt_001",
  "event_type": "NEARBY_SAVED_PLACE",
  "source": "location_service",
  "priority": "normal",
  "occurred_at": "2026-12-06T13:00:00+09:00",
  "expires_at": "2026-12-06T13:02:00+09:00",
  "data": { "place_id": "place_001", "place_name": "안목해변 카페", "distance_m": 800 }
}
```

| 이벤트 | `data` 필드 |
| --- | --- |
| `NEARBY_SAVED_PLACE` | `place_id`, `place_name`, `distance_m` |
| `DESTINATION_APPROACHING` | `place_id`, `place_name`, `distance_m` |
| `PLACE_CLOSED` | `place_id`, `place_name` |
| `ROUTE_CHANGED` | `route_id`, `summary` |
| `NEW_MESSAGE` | `message_id`, `sender`, `summary` |
| `TRAVEL_SCHEDULE_REMINDER` | `item_id`, `title`, `starts_at` |

기본 만료 시간은 발생 후 2분입니다. 같은 `event_id`와 동일 대상의 반복 이벤트는 중복으로 처리합니다. 대기 큐는 만료를 먼저 확인하고 우선순위가 같으면 발생 시각에 따라 처리합니다. 안내 간격은 최소 8초입니다. 저장 장소는 800 m 이내에서 감지하고 1,000 m 밖에서 다음 진입을 기다립니다. 목적지는 각각 500 m와 700 m입니다. 주변 감지 재알림에는 동일 대상 중복 시간도 적용됩니다.

등록된 메시지는 요청이 있을 때만 모의 메시지 도구로 본문을 확인합니다. 접근 안내 후 사용자가 경유를 요청하면 변경안을 만들며, 적용할 때는 Phase 3의 별도 음성 승인 흐름을 사용합니다.

## Phase 5 팀 API

이 절은 외부 여행 API와 JARVIS 사이의 연동 계약입니다. 팀 서버 URL을 설정하면 JARVIS는 `POST {기본 URL}/tools/{도구명}`으로 호출합니다. 예를 들어 `POST /tools/get_saved_places` 요청은 다음과 같습니다.

```json
{
  "session_id": "발급된_음성_세션_식별자",
  "arguments": {"region": "강릉", "category": "카페"}
}
```

인증이 필요한 경우 `Authorization: Bearer <팀 API 토큰>` 헤더를 사용합니다. 성공은 HTTP 2xx와 `{"ok": true, "data": {…}}` 형식입니다. `data`는 위 도구 표의 항목을 사용합니다. 장소에는 `place_id`, `name`, `region`, `category`, `lat`, `lng`, `parking_available`, `opening_hours`가 필요합니다. 경로는 `route_id`, `origin` 좌표, `destination_place_id`, `waypoint_ids`, `distance_m`, `duration_sec`를 사용합니다.

도구 11개가 팀 API에 매핑됩니다. 승인·취소는 JARVIS가 처리합니다. 변경 제안 단계에서는 팀 API에 쓰기 요청을 보내지 않습니다. 승인 직후 요청에 `Idempotency-Key`를 추가하므로 서버는 같은 키의 변경을 한 번만 적용하고 저장된 결과를 반환해야 합니다. JARVIS는 타임아웃 후 다시 음성 승인한 경우 같은 키로 요청합니다.

콘솔 및 도구 응답의 `mode`로 `mock`과 `live`를 구분합니다. 팀 서버의 타임아웃이나 인증 오류는 도구 오류로 표시합니다. 팀 모드에서 받을 이벤트에는 `"mode": "live"`를 지정합니다. 활성 세션에서 조회한 저장 장소와 경로 정보를 사용해 좌표 입력을 평가합니다. 독립 위치 서비스는 저장 장소 접근 및 목적지 접근 이벤트를 직접 등록할 수 있습니다.

로컬 콘솔에서 외부 발신 테스트를 할 때는 브라우저 개발자 도구의 네트워크 탭에서 `/api/events/{channel}/stream` 요청의 채널 UUID를 확인합니다. 외부 배포의 인증 및 네트워크 정책은 팀 서버 환경에 맞춰 적용합니다.

## 길목 현재 장면 분석

“여기 어디야?” 기능의 API입니다. 판정 규칙과 화면 인식은 [장면 에이전트 문서](VIDEO_SCENE_AGENT.md)에 있습니다. 두 API 모두 `Authorization: Bearer <family 토큰>`이 필요하고, 본문의 `round_id`가 현재 회차와 다르면 409입니다.

**`POST /api/gilmok/sessions/{room_id}/playback`** — 플레이어의 재생 위치를 알립니다. 영상 화면이나 소리는 받지 않습니다.

```json
{"round_id": "…", "video_id": "8UcatfmTnnk", "current_time_sec": 412.1, "duration_sec": 1891,
 "player_state": "playing", "playback_rate": 1, "device_id": "…", "title": "…",
 "captured_at": "2026-12-09T07:05:28Z", "snapshot": "speech_started"}
```

`player_state`는 `unstarted|playing|paused|buffering|ended|cued|closed`이고 `closed`면 재생 위치를 지웁니다. `snapshot`(`speech_started|manual`)을 주면 그 시각을 고정한 스냅숏을 만들어 `{"snapshot": {"id": …}}`로 돌려줍니다(회차당 최근 12개).

**`POST /api/gilmok/sessions/{room_id}/scene-analysis`**

```json
{"round_id": "…", "snapshot_id": "…", "question": "여기 어디야?",
 "analysis_mode": "current_frame", "frames": [{"time_sec": 400.5, "data": "<JPEG base64>"}]}
```

- `analysis_mode`: `current_frame`(화면 1~3장, JPEG, 장당 450KB 이하) 또는 `current_scene`(프레임 없이 YouTube 구간 분석). `snapshot_id`가 없으면 서버가 아는 최신 재생 위치를 씁니다.
- 영상 동선(`scene_timeline`)이 그 시각을 읽어 두었으면 요청한 방식과 상관없이 동선에서 바로 답하고 응답의 `analysis_mode`는 `timeline`입니다. 동선 답이 불확실(앞 장소를 이어 붙인 추정 등)하고 프레임이 있으면 프레임을 읽습니다. 동선 답에는 `timeline_stop`(구간, 근거 종류와 시각)이 붙습니다.
- 응답과 회차 상태의 `scene_analysis`: `status`(processing/ready/no_place/error), `verification_status`(verified/candidate/ambiguous/unknown/error), `candidates[]`(이름, 지역, `presence`, `evidence_level`, `evidence_items[]`, `reasoning`, `map_match`, 주소와 출처, 좌표는 카카오 확인 때만), `verification`(`state` pending/done, `method` kakao/web_search/none), `analyzed_frames` 또는 `analyzed_segments`, `metrics`(지연·호출 수·토큰·추정 비용·캐시 여부·정책 버전).
- `current_frame`은 지도 확인 전에 먼저 답하고(`map_match: "pending"`), 확인이 끝나면 같은 `id`의 결과를 WebSocket으로 갱신합니다.
- 오류: 422(프레임 형식·개수), 409(회차 변경·스냅숏 만료·같은 장면 처리 중), 429(분석 슬롯 사용 중), 503(필요한 API 키 없음), 502(모델 응답 실패).
- 저장은 기존 `save_video_place` 동작을 그대로 씁니다. `scene_analysis`의 후보도 저장할 수 있으며 중복은 막고, `ambiguous` 후보는 409로 거절합니다.

**회차 상태의 `scene_timeline`** — 재생 보고(`/playback`)를 받으면 서버가 그 영상의 장소 타임라인을 만들거나 캐시에서 붙입니다. 공유 역할과 `family`만 봅니다.

```json
{"video_id": "8UcatfmTnnk", "status": "processing|ready|partial|error", "duration_sec": 1891.4, "version": 9,
 "chunks_total": 7, "chunks_done": 7, "failed": [], "limited": false, "covered": [[0, 300], [300, 600]],
 "segments": [{"start_sec": 370, "end_sec": 474, "place": "소정육교", "region": "세종특별자치시", "category": "교통",
               "moving": false, "named": true, "evidence": "소정육교", "evidence_type": "sign", "evidence_sec": 370}],
 "mentioned": [{"name": "성심당", "time_sec": 572}],
 "metrics": {"api_calls": 7, "input_tokens": 174822, "output_tokens": 5397, "estimated_cost_usd": 0.065939,
             "latency_ms": 13984, "model": "gemini-3.5-flash-lite", "fps": 1, "chunk_sec": 300, "policy_version": "timeline-v1"}}
```

`segments`는 영상에서 읽은 추정 동선이며 확인된 주소가 아닙니다. `place`가 빈 구간은 단서가 없던 구간입니다.

## 길목 영상 장소 분석과 콘텐츠 DB

**`POST /api/gilmok/sessions/{room_id}/video-analysis`** — `Authorization: Bearer <family 토큰>`

```json
{"round_id": "…", "url": "https://youtu.be/…", "analysis_mode": "live", "duration_sec": 803, "refresh": false}
```

- `analysis_mode`는 `precomputed|live|hybrid|public_info`이고, 없으면 서버의 `VIDEO_ANALYSIS_MODE`를 씁니다. `url`과 `content_id` 중 하나가 필요합니다. `duration_sec`는 영상을 처음 분석할 때 필요합니다. `refresh`가 `true`면 저장된 분석을 쓰지 않고 다시 읽습니다(유료).
- 응답 `status`: `ready|no_place|not_registered|review_pending|error`. `result_source`: `precomputed|live_ai|public_info|mock`.
- `candidates[]`에 `scenes[]`(`start_sec`, `end_sec`, `duration_sec`, `short_clip`, `estimated`, `clip_url`)와 `image`(`kind`: `video_frame|reference_photo|video_thumbnail`)가 추가됐습니다.
- 지점이 여럿이면 `verification_status`가 `ambiguous`이고 `choices[]`(`place_id`, `name`, `address`)가 옵니다. `save_video_place`에 고른 `place_id`를 함께 보내면 그 지점으로 저장합니다.
- 찜은 기존 `save_video_place` 동작을 씁니다. 같은 카카오 장소 ID도 중복으로 보고, 저장한 항목에 `saved_at`이 붙습니다.
- `comparison[]`의 각 후보에 `detour_source`(`kakao` 실제 길찾기, `scenario` 시연 고정값)와 `onward_min`(경유지에서 집까지)이 붙습니다. `verdict`가 `dwell_needed`면 `dwell_choice`로 체류 시간을 정해야 `eta`가 나옵니다. 우회 시간을 구하지 못한 찜은 `unavailable`이고 `reason`에 이유가 있습니다.
- 차량 역할의 상태에 `route_basis`(`origin`, `home`, `direct_min`, `measured_at`)가 붙습니다. 우회 시간을 구하기 전에는 `null`입니다.
- **`POST /api/gilmok/sessions/{room_id}/scene-edits`**(family) — `{"round_id", "analysis_id", "candidate_id", "op": "fix|remove|hide|restore", "scene_id", "start_sec", "end_sec"}`. `live_ai` 결과만 고칠 수 있습니다(그 밖에는 409, 잘못된 시간은 422). `scene_id` 없이 `fix`를 보내면 장면을 새로 넣습니다. 응답은 `analysis`, `wish_updated`, `persisted`입니다.
- 고친 장면과 장소에는 `edited: true`가 붙고, 뺀 장소는 `hidden_places[]`(`id`, `name`)에 있습니다.
- 영상 찜의 저장·취소 응답에는 `persisted`가 붙습니다. `false`면 이번 세션에만 반영되고 파일에는 남기지 못한 것입니다.

`GET /api/content/videos`, `GET /api/content/{video_id}/places`, `POST /api/video/review` 등 콘텐츠 API는 [영상 찜 구조 문서](VIDEO_AGENT_ARCHITECTURE.md#api)에 있습니다.

## Travel 장소 후보

`GET /v1/places/nearby`는 좌표 주변의 카카오 장소와 적재한 관광공사 장소를 중복 없이 합쳐 가까운 순으로 돌려줍니다. 순위와 조건 판정은 하지 않습니다. 이 PC(루프백)에서만 받습니다.

| 요청 값 | 필수 | 설명 |
| --- | --- | --- |
| `lat`, `lng` | 예 | 중심 좌표 |
| `radius_m` | 아니요 | 1~20000, 기본 5000 |
| `kind` | 아니요 | `attraction`(기본), `culture`, `cafe`, `food`, `leports`, `shopping`. 여러 종류는 `kind=cafe&kind=food`처럼 되풀이 |

예: `GET /v1/places/nearby?lat=37.5355&lng=127.3165&radius_m=5000&kind=attraction`

```json
{
  "places": [{
    "id": "kakao:7949686", "name": "세미원", "kind": "attraction", "category": "관광명소",
    "address": "경기 양평군 양서면 양수로 93", "lat": 37.5409, "lng": 127.3239, "distance_m": 894,
    "sources": ["kakao", "visitkorea"], "place_id": "7949686", "tour_content_id": "407051",
    "map_check": "on_map", "maybe_same": [],
    "photo": {"url": "https://…", "license": "Type1", "editable": true, "credit": "출처: 한국관광공사"},
    "tour_modified_on": "2026-11-11"
  }],
  "kakao": "live", "failed_kinds": [],
  "tour_regions": [{"region": "경기도 양평군", "loaded_at": "2026-12-14T07:55:36Z"}]
}
```

| 응답 값 | 설명 |
| --- | --- |
| `id` | `place_id`가 없는 곳도 구분하는 키. `kakao:…` 또는 `tour:…` |
| `kind` / `category` | 두 서비스의 분류를 맞춘 값 / 카카오가 준 원래 분류(없으면 빈 문자열) |
| `sources` | 이번 응답의 값이 온 곳. `["visitkorea"]`여도 `place_id`가 있으면 카카오에도 있는 장소입니다(카카오는 종류마다 최대 15곳만 줌) |
| `map_check` | `on_map` 카카오에 있음 / `unsure` 사람이 확인해야 함 / `not_found` 카카오에서 못 찾음(폐업·개명 가능) |
| `maybe_same` | 같은 곳일 수 있는 카카오 `place_id`. 함께 추천하지 않는 것이 안전합니다 |
| `photo.editable` | `false`면 자르기·합성 금지. `credit` 문구는 항상 표시 |
| `kakao` | `live` 실제 조회 / `fixture` 카카오 키가 없어 **지어낸 예시 값** |
| `failed_kinds` | 카카오에서 받지 못한 종류. 비어 있지 않으면 결과가 일부입니다 |
| `tour_regions` | 관광공사 자료가 있는 지역. 밖에서는 카카오 결과만 나옵니다 |

카카오 값이 들어 있어 응답을 파일이나 DB에 저장하지 않습니다(`place_id`만 저장, R-11). 카카오 검색은 `attraction`, `culture`, `cafe`, `food` 종류마다 한 번 부르고, `leports`와 `shopping`은 관광공사 자료만 씁니다. 잘못된 값은 `422`, 다른 PC에서의 접속은 `403`, 관광공사 파일 오류는 `500`입니다.
