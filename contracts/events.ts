// 자동 생성: server/ 에서 `python -m scripts.export_contracts`. 손으로 고치지 않는다.
// contract_version: 1.3.0-draft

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

/** 음성 턴으로 만든 목록도 이 이벤트로 전달한다(list_version, condition_version 포함). */
export interface CandidatesReadyData {
  list_version: number;
  condition_version: number;
  candidates: Candidate[];
  shortage?: boolean;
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

/** 시스템이 방금 물은 것. "응" 같은 긍정 답은 이 질문에 묶는다.
 * kind가 approve_proposal일 때만 긍정 답이 approve가 된다. */
export interface PendingQuestion {
  question_id: string;
  kind: "approve_proposal" | "more_candidates" | "keep_attrs" | "destination_choice" | "memory_scope" | "other";
  options?: string[];
  /** kind가 approve_proposal일 때 이 질문이 묻는 변경안 ID. "응"이 어느 변경안에 대한 답인지 보여준다. */
  proposal_id?: string | null;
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

export interface SavedContent {
  id: string;
  file_ref: string;
  source_url?: string | null;
  title?: string | null;
  job: JobState;
}

export interface SituationDetectedData {
  trip_id: string;
  kind: "rain" | "delay" | "hours" | "rest";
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
  /** key == 'return_by'일 때만 사용. 기본 10분, 말로 변경 가능(C-2). */
  margin_min?: number | null;
  updated_at: string;
  version: number;
}

/** 응답 문장. 숫자는 M4·M5가 만든 값을 values로 받아 끼우기만 한다(통합 규칙 4). */
export interface TurnReply {
  template_id: string;
  values?: Record<string, unknown>;
  text: string;
  speak?: boolean;
  pending_question?: PendingQuestion | null;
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

/** /v1/ws가 보내는 이벤트. type으로 구분한다. */
export type WsEvent = TurnStateEvent | ContentJobEvent | CandidatesReadyEvent | ItineraryUpdatedEvent | ProposalOpenEvent | ProposalResolvedEvent | ConditionUpdatedEvent | SituationDetectedEvent | VehicleStateEvent;
