// 자동 생성: server/ 에서 `python -m scripts.export_contracts`. 손으로 고치지 않는다.
// contract_version: 1.6.8-draft

/** 변경안에 덧붙이는 안내(1.6). 위반(violations)이 아니고, 일정을 바꾸지 않는다. 문장은 서버가 만든다
 * (화면은 text를 그대로 보여 주고 숫자를 더하거나 빼지 않는다). 화면 규칙: 모르는 kind는 무시한다. */
export interface Advisory {
  /** rain: 승인 전 날씨 검사에서 초안 방문지에 비가 겹친다. */
  kind: "rain";
  /** 안내가 걸리는 방문지(초안 stops의 place_id). */
  place_ids?: string[];
  /** 그 상황이 그치는 시각(예: 비가 그치는 시각). 모르면 비운다. */
  until?: string | null;
  /** 서버가 만든 안내 문장(들리는 문장과 같다). */
  text: string;
  /** 시연용으로 넣은 자료로 만든 안내면 true. */
  simulated?: boolean;
  /** (1.6) 함께 보여 줄 짧은 단서 문장(서버 값, 예: 시연 자료이고 실시간 교통은 반영하지 않았다는 안내). 화면은 그대로 보여 준다. 없으면 보여 주지 않는다. */
  note?: string | null;
}

/** origin은 왜 추천했나, area는 어디에 있나, place.data_source는 정보가 어디서 왔나.
 * 1.4의 새 칸(place, travel_min, detour_min, area)은 모두 선택 칸이다. 숫자는 M4만 채운다(통합 규칙 4).
 * 개발 C의 진짜 추천이 붙으면 place를 필수로 올린다. */
export interface Candidate {
  id: string;
  list_version: number;
  place_id: string;
  /** 목록 전체에서 1부터 이어지는 번호(주제가 바뀌어도 다시 1부터 세지 않는다). 화면 카드의 번호와 말로 고르는 번호("2번", select_candidate.ranks)가 이것이다(1.5.3). */
  rank: number;
  /** 왜 추천했나. 1.5에서 discover(목적지 없이 고른 둘러보기 추천)가 늘었다. 화면 규칙: 모르는 값은 기본 모양으로 그린다. */
  origin: "saved_exact" | "preference" | "similar_to" | "destination_area" | "preloaded" | "discover";
  similar_to?: string | null;
  checks: ConditionCheck[];
  taste: Taste;
  place?: PlaceSummary | null;
  /** 지금 위치에서 이곳까지 걸리는 분. M4가 채운다. */
  travel_min?: number | null;
  /** 이곳에 들르면 늘어나는 주행 시간(분, 올림). 머무는 시간은 넣지 않는다. 목적지가 없거나 다음 지점이 목적지가 아니면 비운다. M4가 채운다(1.5.1 설명). */
  detour_min?: number | null;
  /** 어디에 있나. on_route=가는 길, near_destination=목적지 근처. TBD: 값 이름은 개발 C 확인. */
  area?: "on_route" | "near_destination" | null;
  /** 둘러보기 추천 묶음 제목(1.5, 예: "바다 보며 쉬기"). RecommendResponse.themes 중 하나. 묶음 회전은 화면이 받은 목록 안에서 한다. TBD: 묶음 이름은 개발 C 확인. */
  theme?: string | null;
  /** 카드에 작게 보일 쉬운 말 안내 한 줄(1.6.6, 선택). 지금은 먼 곳 안내 "이동이 길어 귀가가 늦어질 수 있어요." 하나다(고른 지역 밖이거나 귀가 판정이 늦음). 지역 우선 추천을 켠 지역 파일(places216)에서만 채운다. 화면 규칙: 값이 있으면 카드에 그대로 보여 주고, 없으면 아무것도 그리지 않는다. */
  notice?: string | null;
}

/** 음성 턴으로 만든 목록도 이 이벤트로 전달한다(list_version, condition_version 포함). */
export interface CandidatesReadyData {
  list_version: number;
  condition_version: number;
  /** 추천 후보(1.5.3). themes가 있으면 주제(theme)당 최대 MAX_CANDIDATES_PER_THEME(4)곳, 한 목록에 최대 MAX_THEMED_CANDIDATES(16)곳을 한 번에 준다(다음 추천은 서버에 다시 묻지 않고 화면이 주제를 넘긴다). themes가 없으면(목적지 흐름) 한 목록 최대 MAX_CANDIDATES(5)곳이다. 모자라면 실제 개수만 온다(채우지 않는다). 코스에 담을 수 있는 곳은 MAX_STOPS(4)곳이다(POST /v1/itineraries). */
  candidates: Candidate[];
  /** 후보가 상한(themes가 있으면 MAX_THEMED_CANDIDATES(16)곳, 없으면 MAX_CANDIDATES(5)곳)보다 적을 때 true(R-16, 오류가 아니다). */
  shortage?: boolean;
  /** 둘러보기 추천 묶음 제목 목록(1.5, 화면 표시 순서). 후보의 theme가 이 중 하나다. 1.5.3: 주제 순서는 서버 한 곳에서 정한다. 화면은 이 순서를 그대로 그리고 다시 정렬하지 않는다. */
  themes?: string[] | null;
  /** 1.5.3. 서버가 골라 둔 코스 후보 ID(최대 MAX_COURSE_PICK(3)곳, 코스 순서). 이 목록의 후보 중 조건 위반(checks의 violated)이 없는 곳을 취향 점수(taste.score) 높은 순으로 고른다(같으면 rank 순). 모자라면 있는 만큼, 맞는 곳이 없으면 빈 목록이다(화면은 코스를 만들지 않고 안내한다). 화면은 이 ID 그대로 POST /v1/itineraries를 부른다(승인 흐름은 같다). 말로 "코스 만들어 줘"도 같은 후보로 같은 연산을 한다. */
  course_pick?: string[];
  trip_id: string;
}

export interface CandidatesReadyEvent {
  session_id: string;
  /** 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다. */
  seq: number;
  request_id?: string | null;
  contract_version?: string;
  type: "candidates.ready";
  data: CandidatesReadyData;
}

export interface ChangeProposal {
  id: string;
  trip_id: string;
  itinerary_id: string;
  created_by_request_id: string;
  base_version: number;
  condition_version: number;
  trigger: "user" | "rain" | "delay" | "hours" | "rest" | "revert" | "nearby";
  reason: string;
  diff: unknown;
  violations: ConditionCheck[];
  proposed: Itinerary;
  status: "open" | "approved" | "rejected" | "stale" | "cancelled";
  /** 이 초안에 더할 수 있는 경유 후보(1.5, 최대 3곳, 귀가·도착 시각 안에 드는 곳만). M5가 계산한다. 경유를 더하거나 빼는 것은 POST /v1/proposals/{id}/revise로 새 초안을 연다. */
  via_options?: ViaOption[] | null;
  /** (1.6) 이 변경안이 더한 경유지의 시간 내역(늘어나는 운전 분·머무는 분·대기 분·귀가 예정). 경유지를 더하지 않은 변경안이면 비운다. 비교(전후 귀가 예정)는 diff에 있다. */
  detour?: ViaOption | null;
  /** (1.6) 승인 전에 알리는 안내(예: 방문지에 비가 겹침). violations에 넣지 않고 일정도 바꾸지 않는다. 없으면 비운다. */
  advisories?: Advisory[] | null;
}

/** [주인: C / M4] 판정 결과. 상태는 4개뿐이다. */
export interface ConditionCheck {
  key: string;
  state: "met" | "violated" | "unknown" | "not_applicable";
  reason_code: string;
  evidence?: string | null;
  data_source: string;
  /** 계산에 쓴 외부 조회 중 가장 오래된 시각. 외부 조회가 없으면 계산 시각(1.5.1 설명). */
  fetched_at: string;
  basis_time: string;
  basis_clock: "sim" | "real";
  /** '충족이지만 여유 부족' 표시. 지표에서는 met으로 집계(C-2, C-5). */
  flags?: "margin_short"[];
  /** (1.6.2) 귀가 여유(분). 코스 판정(Itinerary.checks)의 key 'return_by'에만 싣는다: 귀가 조건 시각 − 예상 귀가(같은 Itinerary의 return_eta, 분 아래를 버린 시각). 양수는 여유(5 = '5분 여유'), 음수는 늦음(-15 = '15분 늦어요'). 늦었는지는 state(violated)로 판단하고 slack_min은 숫자만 쓴다. violated인데 0일 수 있다(1분 미만 늦음). ChangeProposal.violations의 return_by에도 같은 숫자가 실린다. 화면이 보여 주는 두 시각(분까지)의 차이와 같다. 다른 조건, 후보 판정(Candidate.checks), 예상 귀가나 조건 값을 몰라 unknown인 판정은 null이다. 표시용 숫자이고 state·flags·승인 판단에는 쓰지 않는다. */
  slack_min?: number | null;
}

/** GET /v1/trips/{id}/conditions 응답. 추천·코스·재계획·지표가 모두 이 사본(버전)을 참조한다. */
export interface ConditionLedger {
  trip_id: string;
  version: number;
  conditions: TripCondition[];
}

export interface ConditionUpdatedData {
  /** trip_id, version 포함. 부분 갱신이 아니라 통째로 바꿔 끼운다. 가진 version보다 낮으면 버린다. */
  ledger: ConditionLedger;
  changed_keys: string[];
}

export interface ConditionUpdatedEvent {
  session_id: string;
  /** 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다. */
  seq: number;
  request_id?: string | null;
  contract_version?: string;
  type: "condition.updated";
  data: ConditionUpdatedData;
}

export interface ContentJobData {
  content: SavedContent;
}

export interface ContentJobEvent {
  session_id: string;
  /** 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다. */
  seq: number;
  request_id?: string | null;
  contract_version?: string;
  type: "content.job";
  data: ContentJobData;
}

export interface Dwell {
  min: number;
  max: number;
  source: "user" | "estimate";
}

export type ErrorCode = "STALE_VERSION" | "TURN_CANCELLED" | "PROPOSAL_NOT_OPEN" | "REQUEST_ID_REUSED" | "AMBIGUOUS_TARGET" | "NOT_FOUND" | "VALIDATION_ERROR" | "JOB_FAILED" | "INSUFFICIENT_CANDIDATES" | "PROVIDER_UNAVAILABLE" | "PROVIDER_RATE_LIMITED" | "INTERNAL" | "INVALID_STATE";

export interface ErrorResponse {
  code: ErrorCode;
  message: string;
  request_id?: string | null;
  current_version?: number | null;
  retryable?: boolean;
}

export interface Itinerary {
  id: string;
  version: number;
  status: "draft" | "confirmed" | "superseded";
  stops: Stop[];
  condition_version: number;
  return_eta: string;
  checks: ConditionCheck[];
  route_ref?: string | null;
}

export interface ItineraryUpdatedData {
  trip_id: string;
  /** id, version, condition_version 포함. 가진 일정 version보다 낮으면 버린다. */
  itinerary: Itinerary;
}

export interface ItineraryUpdatedEvent {
  session_id: string;
  /** 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다. */
  seq: number;
  request_id?: string | null;
  contract_version?: string;
  type: "itinerary.updated";
  data: ItineraryUpdatedData;
}

export interface JobState {
  status: "queued" | "analyzing" | "done" | "failed";
  error?: string | null;
}

/** 세션 모드가 바뀜(1.4). 말·버튼 어느 쪽으로 바꿔도 온다. */
export interface ModeChangedData {
  /** mode_version 포함. 가진 mode_version보다 낮으면 버린다. */
  session: SessionState;
  previous_mode: "travel" | "care" | "daily" | "content" | "thinq";
  /** 사용자 턴 없이 읽어 주는 한 줄(예: mode_switch 질문). pending_question이 실릴 수 있다. */
  announce?: TurnReply | null;
}

export interface ModeChangedEvent {
  session_id: string;
  /** 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다. */
  seq: number;
  request_id?: string | null;
  contract_version?: string;
  type: "mode.changed";
  data: ModeChangedData;
}

/** 시스템이 방금 물은 것. "응" 같은 짧은 답은 이 질문에 묶는다.
 * kind가 approve_proposal일 때만 긍정 답이 approve가 된다. 그 밖의 질문에 대한 답은 answer 의도다
 * (mode_switch면 answer{keep|end}, place_confirm이면 answer{yes|no}).
 * 화면 규칙: 모르는 kind는 무시한다(1.4에서 종류가 늘었다).
 * 1.4의 새 종류는 question_id에 대상까지 넣어 만든다(예: "mode_switch:<trip_id>"). */
export interface PendingQuestion {
  question_id: string;
  /** 1.4에서 더한 종류: place_confirm(영상에서 찾은 장소 확인), rating(방문 평가), mode_switch(모드를 나갈 때 진행 중 여행을 둘지), destination(어디로 가는지), condition_value(조건 값, 어느 키인지는 condition_key). place_confirm·rating은 이름만 정했다. */
  kind: "approve_proposal" | "more_candidates" | "keep_attrs" | "destination_choice" | "memory_scope" | "other" | "place_confirm" | "rating" | "mode_switch" | "destination" | "condition_value";
  options?: string[];
  /** kind가 approve_proposal일 때 이 질문이 묻는 변경안 ID. "응"이 어느 변경안에 대한 답인지 보여준다. */
  proposal_id?: string | null;
  /** 보기. 보기 버튼은 TurnCreate.choice에 value를 넣어 터치 턴으로 보낸다. 약속한 보기 값(1.5): unlimited = 상관없어요·제한 없음, skip = 건너뛰기(선택 질문), none = 정해진 곳 없어요(목적지 질문). 그 밖의 value는 질문마다 다르다. */
  choices?: QuestionChoice[];
  /** 질문 대상 ID(mode_switch면 여행 ID, place_confirm이면 장소 ID, rating이면 끝난 여행 ID(1.6) 등). */
  target_id?: string | null;
  /** kind가 condition_value일 때 묻는 조건 키(예: arrive_by, return_by). */
  condition_key?: string | null;
}

/** 후보 카드에 보일 장소 요약. 정보가 어디서 왔는지(data_source)와 기준일(as_of)을 카드에 보인다.
 * 문장에서는 제공처·기준일을 말하지 않는다. 영상에서 온 곳(video)이 아니면 "영상에서 찾은 곳"이라고 하지 않는다. */
export interface PlaceSummary {
  name: string;
  /** 정보 출처. video=영상 분석, team=팀이 미리 등록, kto=한국관광공사, kakao=카카오 장소 검색. */
  data_source: "video" | "team" | "kto" | "kakao";
  /** 정보 기준일(날짜, "YYYY-MM-DD"). */
  as_of?: string | null;
  category?: string | null;
  /** (1.6.8, 선택) 주소. 장소 파일에 있을 때만 채운다. 화면 장소 검색이 지역 이름으로 찾는 데 쓴다. */
  address?: string | null;
  /** (1.6.8, 선택) 지역 이름(예: "경주"). 장소 파일의 지역 이름이 있으면 그 값, 없으면 주소에서 시·군 이름 하나를 뽑고, 뽑기 어려우면 비운다. */
  region?: string | null;
}

export interface ProposalOpenData {
  trip_id: string;
  proposal: ChangeProposal;
  announce?: TurnReply | null;
}

export interface ProposalOpenEvent {
  session_id: string;
  /** 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다. */
  seq: number;
  request_id?: string | null;
  contract_version?: string;
  type: "proposal.open";
  data: ProposalOpenData;
}

export interface ProposalResolvedData {
  trip_id: string;
  proposal_id: string;
  status: "approved" | "rejected" | "stale" | "cancelled";
  /** status == approved이면 새 확정 일정 버전. 이 버전보다 낮은 일정 이벤트는 버린다. */
  itinerary_version?: number | null;
  input_mode?: "voice" | "touch" | "text" | null;
  /** status == stale이고 초안 고치기(revise)로 닫혔으면 대신 연 새 초안의 변경안 ID(1.5). 옛 초안의 늦은 승인은 받지 않는다. */
  replaced_by?: string | null;
}

export interface ProposalResolvedEvent {
  session_id: string;
  /** 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다. */
  seq: number;
  request_id?: string | null;
  contract_version?: string;
  type: "proposal.resolved";
  data: ProposalResolvedData;
}

/** 질문의 보기 하나. 음성 답은 answer{value}, 보기 버튼은 터치 턴의 choice로 같은 value를 보낸다. */
export interface QuestionChoice {
  value: string;
  label: string;
}

export interface SavedContent {
  id: string;
  file_ref: string;
  source_url?: string | null;
  title?: string | null;
  job: JobState;
}

/** GET /v1/sessions/{id} 응답. M6 세션 상태(Trip과 분리). */
export interface SessionState {
  session_id: string;
  mode: "travel" | "care" | "daily" | "content" | "thinq";
  /** 모드가 바뀔 때마다 1씩 오른다. 가진 것보다 낮은 mode.changed는 버린다. */
  mode_version: number;
  active_trip_id?: string | null;
  /** 모드가 마지막으로 바뀐 시각(질문이 바뀌어도 그대로). */
  updated_at: string;
  /** 지금 서버가 기다리는 질문(1.4). SessionState가 나가는 어디서나(GET 세션, PUT 모드 응답, mode.changed의 session) 같은 값이다. 이벤트를 놓친 화면이 다시 붙었을 때 보기 버튼을 그리는 데도 쓴다. 없거나 만료됐으면 null. */
  pending_question?: PendingQuestion | null;
}

export interface SituationDetectedData {
  trip_id: string;
  kind: "rain" | "delay" | "hours" | "rest" | "nearby" | "clock";
  simulated: boolean;
  itinerary_version: number;
  basis_time: string;
  details?: Record<string, unknown>;
}

export interface SituationDetectedEvent {
  session_id: string;
  /** 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다. */
  seq: number;
  request_id?: string | null;
  contract_version?: string;
  type: "situation.detected";
  data: SituationDetectedData;
}

export interface Stop {
  place_id: string;
  arrive: string;
  depart: string;
  visited?: boolean | null;
  dwell: Dwell;
  /** 장소 이름·요약(1.5.1, 선택). M5가 채운다. 모양은 Candidate.place와 같다. */
  place?: PlaceSummary | null;
}

export interface Taste {
  score: number;
  reasons: string[];
}

export interface TripCondition {
  key: string;
  value: unknown;
  scope: "trip" | "long_term";
  source: "utterance" | "touch" | "location" | "api" | "injected" | "profile";
  stated_unlimited?: boolean | null;
  /** key가 'return_by' 또는 'arrive_by'일 때만 사용. 기본 10분, 말로 변경 가능(C-2). */
  margin_min?: number | null;
  updated_at: string;
  version: number;
  /** 1.5.1. key가 'return_by' 또는 'arrive_by'이고 value가 "HH:MM"일 때 서버(M6)가 채운다: 값을 정한 때 이후 처음 오는 그 시각(날짜 포함). 도착·귀가 순서 검사는 이 값으로 비교한다. 그 밖에는 비운다. */
  due_at?: string | null;
}

/** 응답 문장. 숫자는 M4·M5가 만든 값을 values로 받아 끼우기만 한다(통합 규칙 4). */
export interface TurnReply {
  template_id: string;
  values?: Record<string, unknown>;
  text: string;
  speak?: boolean;
  pending_question?: PendingQuestion | null;
  /** 화면이 실행할 화면 동작(1.5, {action, text}). ui_action 의도가 통과했을 때만 있다. text는 사용자가 한 말이므로 글자로만 쓴다(검색창에 넣기). 마크업이나 명령으로 해석하지 않는다. */
  ui_action?: UiActionSlots | null;
  /** 지금 할 수 있는 말 예시(1.5). 화면은 버튼으로 보이고, 누르면 그 글을 텍스트 턴으로 보낸다(음성과 같은 길). */
  suggestions?: string[] | null;
  /** 서버가 만든 이 응답의 소리(1.5.2). 있으면 화면이 speech_url을 만들어 speak(text, turn_id, {speech_url})로 넘긴다(speech_url = GET /v1/speech/{speech_id}). M1이 그 주소로 받아 재생하고, 404거나 받지 못하면 단말 TTS로 text를 읽는다. 서버 TTS가 켜졌을 때(TTS_ENGINE) 채운다(꺼져 있거나 하루 한도·글자 상한이면 null). GET 시간 초과가 이어져 쉬는 동안(시간 초과 쉼)에는 null이다(소리가 캐시에 다 있는 응답만 예외로 채운다). mode.changed의 announce는 만들기를 시작하지 않아, 소리가 캐시에 없으면 null이다. 턴은 소리를 기다리지 않으므로 아직 만드는 중일 수 있다: GET이 최대 3.5초 기다렸다가 내거나 404다(speech_id가 있어도 소리가 아직 없을 수 있다. 클라이언트의 소리 받기 제한은 3.5초보다 길어야 한다). 소리는 늘 이 응답의 text 그대로다(들리는 문장 = 실린 질문). 없으면 지금처럼 단말 TTS로 text를 읽는다. */
  speech_id?: string | null;
}

/** 서버가 보내는 상태는 processing → speaking | failed | cancelled.
 * listening·done은 단말만 안다. TBD(0일차): UI-1과 보고 방식 확정.
 * 화면 규칙: state가 speaking이면 reply가 반드시 있고 그 문장을 말하기 시작한다.
 * failed이면 error가 반드시 있다. 그 밖의 상태에는 reply·error가 없다.
 * 한 턴이 만든 상태 이벤트(candidates.ready 등)는 그 턴의 speaking보다 먼저 도착한다.
 * cancelled 턴의 늦은 결과는 반영하지 않는다. */
export interface TurnStateData {
  turn_id: string;
  state: "listening" | "processing" | "speaking" | "done" | "cancelled" | "failed";
  /** state == "speaking"일 때만 있고, 그때는 필수. 이 문장을 말하기 시작한다. */
  reply?: TurnReply | null;
  /** state == "failed"일 때만 있고, 그때는 필수. */
  error?: ErrorResponse | null;
}

export interface TurnStateEvent {
  session_id: string;
  /** 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다. */
  seq: number;
  request_id?: string | null;
  contract_version?: string;
  type: "turn.state";
  data: TurnStateData;
}

/** ui_action(1.5). 서버는 action이 observed.ui_actions(지금 화면에서 가능한 동작) 안에 있을 때만 통과시키고
 * 응답 TurnReply.ui_action으로 화면에 넘긴다(action과 text 그대로). action은 카탈로그 이름만 받는다. */
export interface UiActionSlots {
  action: "show_current_location" | "show_overview" | "pause_guidance" | "resume_guidance" | "show_all_places" | "show_recommended" | "next_recommendation" | "prev_recommendation" | "search_places" | "show_map" | "mute_voice" | "unmute_voice";
  /** search_places의 검색어(말한 그대로). */
  text?: string | null;
}

export interface VehicleState {
  lat: number;
  lng: number;
  heading: number;
  progress: number;
  moving: boolean;
  speed_kmh: number;
  t_sim: string;
}

export interface VehicleStateEvent {
  session_id: string;
  /** 재연결 시 누락 복구용 순번. 발행 순서일 뿐 계산의 최신 여부는 아니다. 최신 여부는 자원의 version으로 판단한다. */
  seq: number;
  request_id?: string | null;
  contract_version?: string;
  type: "vehicle.state";
  data: VehicleState;
}

/** 코스 초안에 더할 수 있는 경유 후보 하나(1.5). 숫자는 M5가 채운다(통합 규칙 4). */
export interface ViaOption {
  place_id: string;
  name?: string | null;
  /** 이곳을 들르면 늘어나는 운전 시간(분, 0 이상). */
  extra_drive_min: number;
  /** 이곳을 들렀을 때의 귀가 예정 시각. 귀가 시각 조건이 없으면 비울 수 있다. */
  return_eta?: string | null;
  /** (1.6) 이곳에서 머무는 분(대기 분은 빼고). M5 계산에 쓴 값이다. */
  stay_min?: number | null;
  /** (1.6) 이곳에서 기다리는 분(줄·주문 대기). 머무는 분과 따로 보여 준다. 없으면 대기 없음. */
  wait_min?: number | null;
}

/** /v1/ws가 보내는 이벤트. type으로 구분한다. */
export type WsEvent = TurnStateEvent | ContentJobEvent | CandidatesReadyEvent | ItineraryUpdatedEvent | ProposalOpenEvent | ProposalResolvedEvent | ConditionUpdatedEvent | SituationDetectedEvent | VehicleStateEvent | ModeChangedEvent;
