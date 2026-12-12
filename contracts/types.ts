// 자동 생성: server/ 에서 `python -m scripts.export_contracts`. 손으로 고치지 않는다.
// contract_version: 1.3.0-draft

export interface BridgeErrorEvent {
  t_device: number;
  turn_id?: string | null;
  name: "error";
  error_code: string;
}

export interface Candidate {
  id: string;
  list_version: number;
  place_id: string;
  rank: number;
  origin: "saved_exact" | "preference" | "similar_to" | "destination_area" | "preloaded";
  similar_to?: string | null;
  checks: ConditionCheck[];
  taste: Taste;
}

export interface ChangeProposal {
  id: string;
  trip_id: string;
  itinerary_id: string;
  created_by_request_id: string;
  base_version: number;
  condition_version: number;
  trigger: "user" | "rain" | "delay" | "hours" | "rest" | "revert";
  reason: string;
  diff: unknown;
  violations: ConditionCheck[];
  proposed: Itinerary;
  status: "open" | "approved" | "rejected" | "stale" | "cancelled";
}

/** [주인: C / M4] 판정 결과. 상태는 4개뿐이다. */
export interface ConditionCheck {
  key: string;
  state: "met" | "violated" | "unknown" | "not_applicable";
  reason_code: string;
  evidence?: string | null;
  data_source: string;
  fetched_at: string;
  basis_time: string;
  basis_clock: "sim" | "real";
  /** '충족이지만 여유 부족' 표시. 지표에서는 met으로 집계(C-2, C-5). */
  flags?: "margin_short"[];
}

/** GET /v1/trips/{id}/conditions 응답. 추천·코스·재계획·지표가 모두 이 사본(버전)을 참조한다. */
export interface ConditionLedger {
  trip_id: string;
  version: number;
  conditions: TripCondition[];
}

/** 응답은 ConditionLedger. 바뀐 조건만 보낸다. 원장 버전이 오르면 M6는
 * 열린 변경안을 stale로 돌린다. */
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
}

export interface DemoInject {
  request_id: string;
  kind: "rain" | "delay" | "hours" | "rest";
  params?: Record<string, unknown>;
  simulated?: true;
}

/** POST /v1/demo/inject 응답. 감지 결과와 변경안은 WS(situation.detected, proposal.open)로 온다. */
export interface DemoInjectResult {
  request_id: string;
  kind: "rain" | "delay" | "hours" | "rest";
  simulated?: true;
  replayed?: boolean;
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

export type IntentType = "start_travel" | "recommend" | "set_condition" | "set_destination" | "set_margin" | "select_candidate" | "approve" | "reject" | "hold" | "revert" | "stop_suggestions" | "more_details" | "remember" | "forget" | "find_similar" | "request_rest" | "end_trip" | "unknown";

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

export interface ItineraryCreate {
  request_id: string;
  trip_id: string;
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

/** 턴을 보낼 때 사용자가 화면·음성으로 보고 들은 것. 승인과 번호 선택은 여기에 묶는다. */
export interface Observed {
  proposal_id?: string | null;
  itinerary_version?: number | null;
  list_version?: number | null;
  condition_version?: number | null;
}

/** 시스템이 방금 물은 것. "응" 같은 긍정 답은 이 질문에 묶는다.
 * kind가 approve_proposal일 때만 긍정 답이 approve가 된다. */
export interface PendingQuestion {
  question_id: string;
  kind: "approve_proposal" | "more_candidates" | "keep_attrs" | "destination_choice" | "memory_scope" | "other";
  options?: string[];
  /** kind가 approve_proposal일 때 이 질문이 묻는 변경안 ID. "응"이 어느 변경안에 대한 답인지 보여준다. */
  proposal_id?: string | null;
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

export interface RecommendRequest {
  request_id: string;
  base_version: number;
}

export interface RecommendResponse {
  list_version: number;
  condition_version: number;
  candidates: Candidate[];
  shortage?: boolean;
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
}

export interface SttFinalEvent {
  t_device: number;
  turn_id?: string | null;
  name: "stt_final";
  text: string;
  t_speech_end: number;
}

export interface SttPartialEvent {
  t_device: number;
  turn_id?: string | null;
  name: "stt_partial";
  text: string;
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
}

export interface TripCondition {
  key: string;
  value: unknown;
  scope: "trip" | "long_term";
  source: "utterance" | "touch" | "location" | "api" | "injected" | "profile";
  stated_unlimited?: boolean | null;
  /** key == 'return_by'일 때만 사용. 기본 10분, 말로 변경 가능(C-2). */
  margin_min?: number | null;
  updated_at: string;
  version: number;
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
  session_id: string;
  request_id: string;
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

/** POST /v1/trips/{id}/end 응답. */
export interface TripSummary {
  trip: Trip;
  visits: VisitSummary[];
  expired_condition_keys: string[];
  replayed?: boolean;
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
}

/** 응답 문장. 숫자는 M4·M5가 만든 값을 values로 받아 끼우기만 한다(통합 규칙 4). */
export interface TurnReply {
  template_id: string;
  values?: Record<string, unknown>;
  text: string;
  speak?: boolean;
  pending_question?: PendingQuestion | null;
}

/** POST /v1/eval/text-turn 응답(동기). POST /v1/turns는 202 + Turn만 돌려주고
 * 결과는 WS turn.state로 보낸다. */
export interface TurnResult {
  turn: Turn;
  intent: Intent;
  reply?: TurnReply | null;
}

export interface VisitSummary {
  place_id: string;
  arrive: string;
  depart: string;
  memory_id: string;
}
