// 자동 생성: server/ 에서 `python -m scripts.export_contracts`. 손으로 고치지 않는다.
// contract_version: 1.6.9-draft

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

/** POST /v1/trips/{id}/ask 본문(1.5, 준비 질문 걸기). 응답은 AskResult.
 * - key가 있으면 그 질문 하나를 다시 건다. 답하면 순서(PrepQuestionKey)대로 남은 질문 중 아직 모르는 것을 잇고,
 * 없으면 바로 추천한다(1.5.3).
 * - key가 없으면 "처음부터 다시"("조건 다시 고를게"): 첫 질문(companions)부터 순서대로 다시 묻고, 이미 아는 답도
 * 다시 물어 덮어쓴다. 마지막 답 뒤에 바로 추천한다(1.5.3). */
export interface AskRequest {
  request_id: string;
  /** 다시 걸 질문. 없으면 처음부터 다시. */
  key?: "destination" | "arrive_by" | "return_by" | "companions" | "mood" | null;
}

/** POST /v1/trips/{id}/ask 응답. 건 질문은 reply.pending_question에 있다. */
export interface AskResult {
  reply: TurnReply;
  replayed?: boolean;
}

export interface BridgeErrorEvent {
  t_device: number;
  turn_id?: string | null;
  name: "error";
  error_code: string;
  /** 서버 STT가 보낸 안내 문장(SttResult.say 그대로, 1.5.2). 화면은 있으면 이 문장을, 없으면(셸 자체 실패, 셸 쪽 STT_FAILED: 네트워크·200 아닌 응답·4초 시간 초과·깨진 응답) 화면의 기본 문장 하나를 보이거나 읽는다. */
  say?: string | null;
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

/** 응답은 ConditionLedger. 바뀐 조건만 보낸다. 원장 버전이 오르면 M6는
 * 열린 변경안을 stale로 돌린다.
 * 
 * 1.5.3
 * - 이 API는 추천을 다시 계산하지 않는다. 저장한 뒤 화면이 추천을 다시 불러야 한다(POST /v1/trips/{id}/recommend,
 * base_version은 응답 원장의 version). 그 전의 후보 목록으로는 코스를 만들 수 없다(STALE_VERSION).
 * - 여러 조건을 한 번에 저장할 수 있다(set 여러 개, 버전은 한 번 오른다). set에 있는 키를 묻던 음성 질문
 * (condition_value, 준비 질문 포함)이 걸려 있으면 서버가 지운다. 화면이 답한 질문에 늦게 온 말이 답하지 않는다.
 * - mood는 값 하나 또는 목록이다(ConditionKey 설명의 저장 규칙). */
export interface ConditionPatch {
  request_id: string;
  base_version: number;
  set?: TripConditionInput[];
  remove?: string[];
}

/** multipart 폼 전체. 파일과 ContentCreate를 따로 받으면 422가 나서 상속으로 합친다. */
export interface ContentUpload {
  request_id: string;
  title?: string | null;
  source_url?: string | null;
  file: Blob;
}

/** 승인·결정 API의 응답. */
export interface DecisionResult {
  proposal: ChangeProposal;
  itinerary?: Itinerary | null;
  replayed?: boolean;
  /** (1.6.1) 결정과 함께 서버가 건 질문과 그 문장. 명세 흐름에서 카페 변경안을 거절하면(버튼 [다음에 갈게요]) 말 "다음에 가자"와 같은 일(거절 + 다음에 갈 곳 저장 + 직행 확인 질문)을 하고 같은 문장(rest.later)을 싣는다. 다른 변경안이 아직 열려 있으면 말과 같이 질문을 걸지 않고 질문 없는 문장(rest.later.noq)과 pending_question null을 싣는다(거절·저장은 한다). text를 읽어 주고 pending_question의 보기를 그린다. speech_id는 그 문장의 미리 만든 소리가 서버 TTS 캐시에 있을 때만 붙는다(없으면 null, 단말 TTS로 text를 읽는다). 그 밖의 결정이면 null. 같은 request_id로 다시 보낸 결정은 처음 reply를 그대로 돌려준다(replayed, 질문을 다시 걸지 않는다). 다른 요청으로 이미 거절된 안을 다시 거절하면 null. */
  reply?: TurnReply | null;
}

/** GET /v1/demo/clock?session_id= 응답(1.6). 그 세션의 진행 중 여행이 판단에 쓰는 시각(읽기만, 시계를 만들거나
 * 흐르게 하지 않는다). */
export interface DemoClock {
  /** 판단 기준 시각(KST). */
  now: string;
  /** sim이면 시연 시계, real이면 서버 시각. */
  basis_clock: "sim" | "real";
  /** 시연 시계가 멈춰 있으면 true(kind=clock 주입은 이때만 받는다). real이면 false. */
  frozen: boolean;
}

export interface DemoInject {
  /** (1.6.9, 선택) 상황을 넣을 여행. 주면 그 여행에만 넣는다(모르는 여행이면 NOT_FOUND). 없으면 지금과 같이 확정 코스가 있는 진행 중 여행 하나를 서버가 고른다(여러 개면 VALIDATION_ERROR). */
  trip_id?: string | null;
  request_id: string;
  /** nearby(1.5): 근처에 찜한 곳. clock(1.6): 시연 시계를 앞으로 옮긴다(params.at = "HH:MM", 여행 날짜 안, 시연 시계가 멈춰 있을 때만). 옮기면 열린 변경안은 stale로 닫힌다. */
  kind: "rain" | "delay" | "hours" | "rest" | "nearby" | "clock";
  params?: Record<string, unknown>;
  simulated?: true;
}

/** POST /v1/demo/inject 응답. 감지 결과와 변경안은 WS(situation.detected, proposal.open)로 온다. */
export interface DemoInjectResult {
  request_id: string;
  kind: "rain" | "delay" | "hours" | "rest" | "nearby" | "clock";
  simulated?: true;
  replayed?: boolean;
}

/** POST /v1/trips/{id}/depart 본문(1.5, 다음 목적지로 출발). 응답은 Trip(progress 포함).
 * 지금 방문지를 방문 기록(Stop.visited)에 남기고 다음 방문지로 간다. 재계획·귀가 예정은 M5가 한다. */
export interface DepartRequest {
  request_id: string;
  /** 확정 일정 버전(넣으면 다를 때 거절). TBD: 필수 여부는 서버 ⑧에서 정한다. */
  base_version?: number | null;
}

/** 조건 원장 destination 키의 값. */
export interface Destination {
  place_id: string;
  name: string;
  /** 추천을 어디서 찾을지. both=가는 길과 목적지 근처 모두, on_route=가는 길, near_destination=목적지 근처. 서버가 항상 채운다(말이 없으면 both). set_destination 슬롯 area와 같은 값이다. */
  area: "both" | "on_route" | "near_destination";
  /** 사용자가 말하거나 입력한 말(예: "양평"). 검색에 쓴 그대로. */
  query?: string | null;
  lat?: number | null;
  lng?: number | null;
}

/** POST /v1/trips/{id}/destination 응답.
 * set=1곳이라 저장함, choose=2~3곳이라 destination_choice 질문, not_found=0곳(원장 그대로). */
export interface DestinationResult {
  status: "set" | "choose" | "not_found";
  ledger: ConditionLedger;
  destination?: Destination | null;
  question?: PendingQuestion | null;
  replayed?: boolean;
}

/** POST /v1/trips/{id}/destination 본문. query(검색할 말)와 place_id(보기에서 고른 장소) 중 하나만 보낸다.
 * set의 조건(예: arrive_by)은 목적지와 한 번의 원장 반영으로 저장한다. */
export interface DestinationSet {
  request_id: string;
  base_version: number;
  query?: string | null;
  place_id?: string | null;
  area?: "both" | "on_route" | "near_destination";
  set?: TripConditionInput[];
}

/** POST /v1/metrics/device-logs 응답. */
export interface DeviceLogAck {
  batch_id: string;
  accepted: number;
  replayed?: boolean;
}

export interface DeviceLogBatch {
  batch_id: string;
  session_id: string;
  events: (MateWakeEvent | SttPartialEvent | SttFinalEvent | SpeechStartEvent | TtsDoneEvent | TtsStoppedEvent | BridgeErrorEvent)[];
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

/** SCR-10 전용 텍스트 평가 모드(V-03). */
export interface EvalTextTurn {
  session_id: string;
  request_id: string;
  text: string;
}

export interface Evidence {
  t_start: number;
  t_end: number;
  kind: "speech" | "ocr" | "caption" | "frame";
  text?: string | null;
}

export interface ExtractedPlace {
  id: string;
  content_ids: string[];
  status: "confirmed" | "unconfirmed" | "user_confirmed" | "rejected";
  place_id?: string | null;
  name: string;
  method: "auto" | "user_confirm";
  source?: "video_analysis" | "preloaded";
  evidence?: Evidence[];
}

export interface Intent {
  type: IntentType;
  slots?: Record<string, unknown>;
  confidence: number;
  needs_clarification?: boolean;
  clarify_question_id?: string | null;
  /** 의도를 만든 방식. rule=규칙·사전 매칭, llm=LLM 해석, fallback=규칙·LLM 모두 실패해 대체 경로(예: unknown)로 돌린 결과. 필드가 없는 기존 값은 llm으로 읽는다. */
  source?: "rule" | "llm" | "fallback";
}

export type IntentType = "start_travel" | "recommend" | "set_condition" | "set_destination" | "set_margin" | "select_candidate" | "approve" | "reject" | "hold" | "revert" | "stop_suggestions" | "more_details" | "remember" | "forget" | "find_similar" | "request_rest" | "end_trip" | "set_mode" | "ask_status" | "answer" | "ui_action" | "edit_plan" | "depart" | "unknown";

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

export interface ItineraryApprove {
  request_id: string;
  base_version: number;
  proposal_id: string;
  input_mode: "voice" | "touch" | "text";
}

/** POST /v1/itineraries 본문(코스 초안 만들기). 고른 곳은 1곳 이상, MAX_STOPS(4)곳 이하다(1.5.3).
 * 목적지가 있으면 한 자리를 비워 3곳까지 고른다. 서버가 목적지를 붙이지는 않는다. 넘으면 VALIDATION_ERROR. */
export interface ItineraryCreate {
  request_id: string;
  trip_id: string;
  /** 고른 후보 ID(고른 순서). MAX_STOPS(4)곳 이하, 목적지가 있으면 한 자리를 비워 3곳까지(1.5.3). 서버가 목적지를 붙이지는 않는다. */
  candidate_ids: string[];
  list_version: number;
}

export interface JobState {
  status: "queued" | "analyzing" | "done" | "failed";
  error?: string | null;
}

export interface MateWakeEvent {
  t_device: number;
  turn_id?: string | null;
  name: "mate:wake";
}

/** POST /v1/memory 본문. visit_record는 여행 종료 때 M6가 만든다. */
export interface MemoryCreate {
  request_id: string;
  kind: "initial_pref" | "explicit";
  content: string;
}

export interface MemoryItem {
  id: string;
  kind: "initial_pref" | "explicit" | "visit_record";
  content: string;
  deleted_at?: string | null;
}

/** GET /v1/memory 응답. 삭제된 항목은 넣지 않는다(R-17). */
export interface MemoryList {
  items: MemoryItem[];
}

/** PATCH /v1/memory/{id} 본문. DELETE /v1/memory/{id}는 본문 없이 deleted_at을 채운 MemoryItem을 돌려준다. */
export interface MemoryUpdate {
  request_id: string;
  content?: string | null;
  rating?: number | null;
}

/** 1일차 stub부터 남긴다. 출처(source·origin)는 payload에 넣는다(13-6 보완 1). */
export interface MetricEvent {
  session_id: string;
  request_id: string;
  type: string;
  input_mode: "voice" | "touch" | "text";
  simulated: boolean;
  result: "ok" | "fail" | "timeout" | "unknown";
  t_utterance_end?: string | null;
  t_first_response?: string | null;
  t_result?: string | null;
  payload?: Record<string, unknown>;
}

/** GET /v1/metrics/events 응답(기록 원본). TBD(0일차): 경로 이름. */
export interface MetricEventList {
  events: MetricEvent[];
}

/** GET /v1/metrics/summary 응답. TBD(0일차): 집계 항목은 C(M4)가 확정(C-5 두 기준, 대체율, 출처별 수락률). */
export interface MetricsSummary {
  metrics?: Record<string, unknown>;
}

/** PUT /v1/sessions/{id}/mode 본문. request_id 멱등(같은 요청은 같은 결과를 replayed=true로). */
export interface ModeChange {
  request_id: string;
  mode: "travel" | "care" | "daily" | "content" | "thinq";
}

/** PUT /v1/sessions/{id}/mode 응답. */
export interface ModeChangeResult {
  session: SessionState;
  trip?: Trip | null;
  /** travel에서 나갈 때 진행 중 여행이 있으면 mode_switch 질문(여행당 한 번). */
  question?: PendingQuestion | null;
  replayed?: boolean;
}

/** 턴을 보낼 때 사용자가 화면·음성으로 보고 들은 것. 승인과 번호 선택은 여기에 묶는다. */
export interface Observed {
  proposal_id?: string | null;
  itinerary_version?: number | null;
  list_version?: number | null;
  condition_version?: number | null;
  /** 화면에 보이던 질문의 question_id(1.4). 보기 버튼(TurnCreate.choice)은 반드시 넣는다. */
  question_id?: string | null;
  /** 지금 화면에서 할 수 있는 화면 동작 이름(1.5, UI_ACTIONS 카탈로그). 32개 이하, 각 40자 이하. 카탈로그에 없는 이름은 거절하지 않고 서버가 버린다(버린 수만 지표에 남긴다). 그래서 화면이 서버보다 먼저 새 이름을 보내도 된다. ui_action 의도는 걸러낸 목록에 있는 동작만 통과한다. 보내지 않으면 화면 동작 발화는 "지금 화면에서는 할 수 없어요". 호환: 1.4 서버는 이 칸을 모르는 칸으로 거절하므로 서버를 먼저 배포한다. */
  ui_actions?: string[] | null;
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

/** POST /v1/places/{id}/confirm 본문. 응답은 ExtractedPlace. */
export interface PlaceConfirm {
  request_id: string;
  decision: "confirm" | "reject";
  place_id?: string | null;
}

/** GET /v1/places 응답. TBD(0일차): 4-4 표에 없는 API. 찜 목록 화면(SCR-03)에 필요, B·UI-2 확인. */
export interface PlaceList {
  places: ExtractedPlace[];
}

/** 장소 검색 카드 한 장(1.6.7). 장소 요약은 추천 후보와 같은 PlaceSummary다. */
export interface PlaceSearchHit {
  place_id: string;
  place: PlaceSummary;
  /** 올린 사진 파일 이름(web/demo/assets/places 아래, 예: "P433.jpg"). 지역 파일에 올렸다고 적힌 것만. 없으면 비움. */
  photo?: string | null;
  /** 지역 파일의 찜인가. */
  saved: boolean;
  /** 위치가 있어 코스에 넣을 수 있는가(담기 버튼을 켤지). */
  addable: boolean;
}

/** GET /v1/places/search 응답(1.6.7, 읽기만). 지금 서버가 읽는 지역 파일 안에서만 찾는다(외부 API 없음).
 * q가 지역 이름과 같으면 그 지역 장소 전부(찜 먼저), 아니면 이름·업종·주소·지역에 q가 든 곳. 없으면 hits는 빈 목록. */
export interface PlaceSearchResult {
  query: string;
  hits: PlaceSearchHit[];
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

export interface ProposalDecision {
  request_id: string;
  base_version: number;
  decision: "approve" | "reject" | "hold";
  input_mode: "voice" | "touch" | "text";
}

/** 변경안을 만드는 API의 응답: POST /v1/itineraries(코스 초안), POST /v1/trips/{id}/revert.
 * 둘 다 승인 전에는 확정 일정을 바꾸지 않는다. 초안 승인도 변경안 하나로 다룬다
 * (trigger="user", 확정본이 없으면 base_version=0). */
export interface ProposalResult {
  proposal: ChangeProposal;
  replayed?: boolean;
}

/** POST /v1/proposals/{id}/revise 본문(1.5, 코스 초안 고치기). 응답은 ProposalResult(새 초안).
 * 변경안을 고치지 않는다: 옛 초안을 stale로 닫고(ProposalResolvedData.replaced_by = 새 초안 ID) 새 초안을 연다.
 * 변경안은 만든 그대로 승인된다는 불변식을 지키고, 옛 초안의 늦은 "응"은 승인되지 않는다.
 * - reorder: 방문 순서를 바꾼다(뜻은 개발 C 확인).
 * - add_stop: 경유 후보(via_options)를 더한다. place_id 또는 rank(via_options 순번, 1부터) 중 하나.
 * 둘 다 없으면 첫 후보를 더한다.
 * - remove_stop: 방문지를 뺀다. place_id 또는 rank(초안 stops 순번, 1부터) 중 하나. 둘 다 없으면 서버가 409로 거절한다.
 * - move(1.6): 남은 방문지 하나를 to_rank 자리로 옮기고 그 순서 그대로 계산한다. place_id 또는 rank(남은 방문지 순번,
 * 1부터)와 to_rank(옮길 자리, 남은 방문지 기준 1부터)가 모두 필요하다(없으면 422).
 * - fastest(1.6): 남은 방문지를 엔진이 고른 순서(위반이 가장 적고 귀가가 가장 이른 순서)로 다시 짠다. 인자가 없다(넣으면 422).
 * 비교는 새 칸 없이 새 초안의 diff(전후 귀가 예정)로 한다.
 * place_id와 rank를 함께 넣으면 422. to_rank는 move에서만 쓴다(그 밖이면 422). 방문지는 MAX_STOPS를 넘지 않는다. */
export interface ProposalRevise {
  request_id: string;
  /** 고치려는 초안의 확정 기준 버전(ChangeProposal.base_version). */
  base_version: number;
  op: "reorder" | "add_stop" | "remove_stop" | "move" | "fastest";
  place_id?: string | null;
  rank?: number | null;
  /** (1.6) move에서 옮길 자리(남은 방문지 기준, 1부터). */
  to_rank?: number | null;
}

/** 질문의 보기 하나. 음성 답은 answer{value}, 보기 버튼은 터치 턴의 choice로 같은 value를 보낸다. */
export interface QuestionChoice {
  value: string;
  label: string;
}

export interface RecommendRequest {
  request_id: string;
  base_version: number;
  /** 같은 여행에서 장소 검색(GET /v1/places/search)으로 고른 곳(1.6.7, 선택). 찜처럼 추천에 넣고 목적지 목록에서는 앞에 둔다. 코스 만들기·승인은 그대로다(고른 뒤 이 목록의 후보 ID로 POST /v1/itineraries). 지역 파일에 없는 ID는 무시한다. 4곳 이하. */
  include_place_ids?: string[] | null;
}

export interface RecommendResponse {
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
}

/** POST /v1/trips/{id}/revert 본문. 응답은 ProposalResult(trigger="revert"). */
export interface RevertRequest {
  request_id: string;
  base_version: number;
  target_version?: number | null;
}

export interface SavedContent {
  id: string;
  file_ref: string;
  source_url?: string | null;
  title?: string | null;
  job: JobState;
}

/** GET /v1/sessions/{id}/snapshot 응답(1.6.4, 읽기만). 새로고침·재접속한 화면이 지금 상태를 한 번에 받아 통째로 교체한다.
 * 
 * 지난 이벤트를 다시 보내지 않는다(이벤트 재전달 없음). 화면은 이 값으로 그린 뒤 seq가 이 값 이하인 WS 이벤트를 버린다.
 * 읽기는 아무것도 바꾸지 않는다: 질문을 다시 걸거나 유효 시간(60초)을 늘리지 않고, 확정 일정·변경안·후보도 그대로다.
 * 처음 보는 세션은 GET /v1/sessions/{id}처럼 daily로 등록한다. */
export interface SessionSnapshot {
  /** GET /v1/sessions/{id}와 같은 값. pending_question은 지금 유효한 질문만 싣는다(60초 규칙 그대로). 화면은 이 질문의 보기 버튼을 다시 그리되 문장을 다시 읽어 주지 않는다. */
  session: SessionState;
  /** 진행 중 여행(session.active_trip_id). 없으면 null. 진행 상태(progress)와 버전(condition·list·itinerary)을 여기서 읽는다. */
  trip?: Trip | null;
  /** 진행 중 여행의 조건 원장. 여행이 없으면 null. */
  ledger?: ConditionLedger | null;
  /** 진행 중 여행의 확정 일정(trip.itinerary_version 버전, 방문 기록 Stop.visited 포함). 확정본이 없으면 null. */
  itinerary?: Itinerary | null;
  /** 진행 중 여행의 열린 변경안(status open). 승인·거절은 지금처럼 각 변경안 ID와 base_version으로 보낸다. */
  open_proposals?: ChangeProposal[];
  /** 최신 후보 목록(trip.list_version 버전). 추천 전이면 빈 목록. */
  candidates?: Candidate[];
  /** GET /v1/demo/clock과 같은 값(판단 기준 시각, 읽기만). */
  clock: DemoClock;
  /** 이 상태까지 반영된 이 세션의 마지막 WS 이벤트 seq(아직 없으면 0). 화면은 seq가 이 값 이하인 이벤트를 버린다. */
  seq: number;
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

export interface SpeechStartEvent {
  t_device: number;
  turn_id?: string | null;
  name: "speech_start";
  t_speech_start: number;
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

export interface SttFinalEvent {
  t_device: number;
  turn_id?: string | null;
  name: "stt_final";
  text: string;
  t_speech_end: number;
  /** 서버 STT로 받아쓴 결과면 SttResult.stt_id(1.5.2). 단말 STT 결과면 비운다. 화면은 이 값을 TurnCreate.stt_id에 그대로 넣는다. */
  stt_id?: string | null;
}

export interface SttPartialEvent {
  t_device: number;
  turn_id?: string | null;
  name: "stt_partial";
  text: string;
}

/** POST /v1/sessions/{session_id}/stt 응답(1.5.2). 본문은 audio/wav 그대로 올린다(PCM 16bit, 16kHz 모노).
 * 녹음은 startListening부터 stopListening까지이고, 15초가 되면 셸이 스스로 끝내고 올린다.
 * 
 * 화면 순서: status가 ok면 text로 POST /v1/turns(input_mode "voice", stt_id 포함)를 보낸다. ok가 아니면 턴을
 * 만들지 않고 say를 보이거나 읽는다. 서버는 오디오와 받아쓴 글을 저장하거나 로그에 남기지 않는다. */
export interface SttResult {
  status: "ok" | "noisy" | "empty" | "failed";
  /** 받아쓴 글. status가 ok일 때만 있다. */
  text?: string | null;
  /** 이 받아쓰기의 ID(서버가 만든다). 턴과 잇기 위해 TurnCreate.stt_id에 넣는다. */
  stt_id: string;
  /** status가 ok가 아닐 때의 코드(닫힌 목록). noisy → STT_NOISY, empty → STT_EMPTY(처음) 또는 STT_USE_TOUCH(연속 두 번째부터), failed → STT_FAILED. 셸은 브리지 error로 그대로 낸다. */
  error_code?: "STT_NOISY" | "STT_EMPTY" | "STT_USE_TOUCH" | "STT_FAILED" | null;
  /** status가 ok가 아닐 때 화면이 보이거나 읽을 짧은 안내(서버가 만든다). 셸은 브리지 error의 say로 그대로 낸다. 예: "다시 말씀해 주세요", "주변이 시끄러워요, 화면으로 눌러 주세요". */
  say?: string | null;
}

export interface Taste {
  score: number;
  reasons: string[];
}

/** POST /v1/trips 응답. 클라이언트가 base_version·observed에 넣을 현재 버전을 한곳에서 읽는다. */
export interface Trip {
  id: string;
  session_id: string;
  profile_id?: string;
  status: "active" | "ended";
  condition_version: number;
  list_version?: number | null;
  itinerary_id?: string | null;
  itinerary_version?: number;
  started_at: string;
  ended_at?: string | null;
  /** 주행 진행 상태(1.5). 출발 전이면 비운다. 화면 저장소 복원 대신 이것을 읽는다. */
  progress?: TripProgress | null;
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

/** 클라이언트 입력용. updated_at·version은 M6가 clock.now()와 원장 버전으로 채운다. */
export interface TripConditionInput {
  key: string;
  value: unknown;
  scope: "trip" | "long_term";
  source: "utterance" | "touch" | "location" | "api" | "injected" | "profile";
  stated_unlimited?: boolean | null;
  margin_min?: number | null;
}

export interface TripCreate {
  /** (1.6.9, 선택) 시연 출발 시각 "HH:MM". 주면 이 여행의 시연 시계를 시연 날짜의 그 시각으로 두고 시작한다(주행 시연용). 시연 시계(TRAVEL_SIM_START)가 없는 서버면 VALIDATION_ERROR. 없으면 지금과 같다. */
  departure?: string | null;
  session_id: string;
  request_id: string;
  /** 출발·귀가 지역 이름(1.6.5, 선택). 지역 파일이 아는 목적지 이름(예: '양양')이면 그 지역 점에서 출발하고 그리로 돌아온다. 1.6.9부터 지역 파일의 장소 이름(예: '첨성대')도 받아 그 장소 위치에서 출발·귀가한다(목적지 이름이 먼저). 없으면 지금처럼 지역 파일의 집. 모르는 이름은 VALIDATION_ERROR. */
  start?: string | null;
}

/** POST /v1/trips/{id}/end 본문. 평가는 여기 넣지 않는다(요약을 본 뒤에 하고, 건너뛸 수 있다).
 * base_version은 받지 않는다.
 * 
 * 종료 규칙
 * - 같은 요청, 또는 이미 끝난 여행의 종료 요청: 같은 TripSummary를 replayed=true로 돌려준다.
 * - 진행 중인 턴은 취소한다.
 * - 열린 변경안은 cancelled로 돌린다.
 * - scope == "trip"인 조건은 만료한다.
 * - 방문마다 visit_record 기억을 만든다.
 * - 종료 뒤 승인은 PROPOSAL_NOT_OPEN, 그 밖의 바꾸는 요청은 INVALID_STATE. */
export interface TripEnd {
  request_id: string;
}

/** 여행 진행 상태(1.5, 최소 정의). 방문 기록은 Stop.visited, 다음 출발은 POST /v1/trips/{id}/depart. */
export interface TripProgress {
  /** 지금 향하거나 머무는 방문지의 순번(확정 일정 stops의 0부터). 마지막 방문지를 떠난 뒤(귀가 구간)는 stop_index == len(stops)다(검사는 서버 ⑧). */
  stop_index: number;
  /** 그 방문지에 도착해 머무는 중인가(false면 가는 중). */
  at_stop: boolean;
}

/** POST /v1/trips/{id}/end 응답. */
export interface TripSummary {
  trip: Trip;
  visits: VisitSummary[];
  expired_condition_keys: string[];
  replayed?: boolean;
  /** (1.6) 종료와 함께 서버가 건 질문과 그 문장(명세 회고: 버튼으로 끝내도 말로 끝낼 때와 같은 문장). text를 읽어 주고 pending_question의 보기를 그린다. 질문을 걸지 않은 종료면 null. 같은 request_id로 다시 보낸 종료는 처음 reply를 그대로 돌려준다(replayed). 다른 요청으로 이미 끝난 여행을 다시 끝내면(replayed) null. speech_id는 서버 TTS가 켜져 있으면 붙고(1.6.3: 소리가 캐시에 없으면 만들기를 시작만 하고 기다리지 않는다), 꺼져 있거나 하루 한도·글자 상한·시간 초과 쉼이면 null이다(단말 TTS로 text를 읽는다). */
  reply?: TurnReply | null;
  /** (1.6.3) "다음에 갈 곳"으로 남긴 장소의 이름(저장한 순서, 중복 없음). 카페 변경안을 [다음에 갈게요]·말 "다음에 가자"로 거절하면 저장하고(명세 흐름), 그때 문장(rest.later)에 읽어 준 그 이름이다. 없으면 빈 목록. 화면이 보여 주기만 하고 추천·일정에는 쓰지 않는다. 종료 응답에는 종료 때까지 남긴 곳이 실린다. */
  later_places?: string[];
  /** (1.6.3) 회고 답(명세 S13 rating 질문): 장소 ID(VisitSummary.place_id와 같다) → "again"(또 가고 싶어요) 또는 "good"(좋았어요). 답하지 않았거나 "나중에 할게요"면 그 장소 키는 없다(모두 없으면 빈 객체). 별점 숫자는 아니다. 회고 답은 종료 응답 뒤에 오므로 처음 종료 응답은 보통 빈 객체이고, 최신 값은 같은 여행의 종료를 새 request_id로 다시 보내면(replayed=true) 그때의 값으로 돌려준다(같은 request_id 재전송은 처음 응답 그대로). 화면이 보여 주기만 하고 추천에는 쓰지 않는다. */
  ratings?: Record<string, "again" | "good">;
}

export interface TtsDoneEvent {
  t_device: number;
  turn_id: string;
  name: "tts_done";
}

export interface TtsStoppedEvent {
  t_device: number;
  turn_id: string;
  name: "tts_stopped";
  t_stopped: number;
}

export interface Turn {
  id: string;
  session_id: string;
  request_id: string;
  supersedes?: string | null;
  state: "listening" | "processing" | "speaking" | "done" | "cancelled" | "failed";
  input_mode: "voice" | "touch" | "text";
  text?: string | null;
  created_at: string;
}

/** POST /v1/turns/{id}/cancel 본문. 서버는 모르는 ID의 취소도 기록하고,
 * 뒤늦게 도착한 같은 ID의 생성 요청은 TURN_CANCELLED로 거절한다.
 * 응답: 아는 턴이면 200 + Turn, 아직 모르는 턴이면 202(본문 없음, 기록했고 생성이 오면 적용). */
export interface TurnCancel {
  reason: "barge_in" | "new_request" | "user";
  t_speech_start?: number | null;
}

/** 승인 의도는 observed.proposal_id가 유일하게 열린 변경안과 같을 때만 게이트로 넘긴다.
 * 다르면 되묻는다. barge_in인 승인 발화는 재확인한다.
 * 
 * 클라이언트 의무: 아직 speaking을 받지 못한 직전 턴이 있으면 그 ID를 supersedes에 반드시 넣는다.
 * 서버는 도착 순서로 최신을 판단하지 않으므로 supersedes 없는 새 턴은 이전 턴을 취소하지 않는다
 * (같은 세션에 처리 중 턴이 있으면 지표 turn_without_supersedes만 남긴다). */
export interface TurnCreate {
  id: string;
  session_id: string;
  request_id: string;
  supersedes?: string | null;
  input_mode: "voice" | "touch" | "text";
  text?: string | null;
  t_utterance_end?: string | null;
  observed?: Observed;
  barge_in: boolean;
  /** 질문 보기 버튼으로 고른 값(PendingQuestion.choices[].value, 1.4). input_mode가 touch이고 observed.question_id가 있을 때만 넣을 수 있다. 서버는 M2를 거치지 않고 answer 의도로 처리한다. */
  choice?: string | null;
  /** 서버 STT 결과(SttResult.stt_id, 1.5.2)로 만든 턴이면 그 값. 그 세션의 것이고 60초 안에 처음 쓰이면 서버가 받아쓰기 결과와 턴을 잇고 서버가 받아쓴 글로 턴을 처리한다(text는 비교만 하고 지표로 남긴다). input_mode가 voice일 때만 넣을 수 있다(아니면 422). 단말 STT·터치·텍스트 턴과 옛 화면은 비운다. 없거나 모르는·만료된·이미 쓴 값이어도 턴은 예전처럼 text로 처리한다. */
  stt_id?: string | null;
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

/** POST /v1/eval/text-turn 응답(동기). POST /v1/turns는 202 + Turn만 돌려주고
 * 결과는 WS turn.state로 보낸다. */
export interface TurnResult {
  turn: Turn;
  intent: Intent;
  reply?: TurnReply | null;
}

/** ui_action(1.5). 서버는 action이 observed.ui_actions(지금 화면에서 가능한 동작) 안에 있을 때만 통과시키고
 * 응답 TurnReply.ui_action으로 화면에 넘긴다(action과 text 그대로). action은 카탈로그 이름만 받는다. */
export interface UiActionSlots {
  action: "show_current_location" | "show_overview" | "pause_guidance" | "resume_guidance" | "show_all_places" | "show_recommended" | "next_recommendation" | "prev_recommendation" | "search_places" | "show_map" | "mute_voice" | "unmute_voice";
  /** search_places의 검색어(말한 그대로). */
  text?: string | null;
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

export interface VisitSummary {
  place_id: string;
  arrive: string;
  depart: string;
  memory_id: string;
}
