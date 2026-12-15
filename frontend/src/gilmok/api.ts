import { useEffect, useRef, useState } from 'react'

export type Role = 'driver' | 'passenger' | 'presenter' | 'family' | 'guest'
export type Scene = 'save' | 'outbound' | 'return' | 'visit' | 'extend'
export type Host = { id: string; invite: string; roles: Record<Exclude<Role, 'guest'>, string> }
export type Dwell = { min: number; max: number; source: string }
export type Candidate = {
  item_id: string; name: string; category?: string; detour_min?: number; dwell?: Dwell; eta?: [number, number]
  /** kakao: 실제 길찾기로 구한 우회 시간, scenario: 시연용 고정값 */
  detour_source?: 'kakao' | 'scenario'
  verdict: string; reason: string; max_dwell_for_margin?: number | null; max_dwell_for_promise?: number | null
}
export type Proposal = { id: string; version: number; item_id: string; candidate: Candidate; selected: boolean }
export type Visit = {
  id: string; version: number; item_id: string; name: string; scene: Scene; dwell: Dwell; eta_range: [number, number]
  arrived_at: number | null; planned_departure: number | null; departed_at: number | null; eta: number | null
  departure_unconfirmed: boolean; promise_note: string | null
}
export type Item = {
  id: string; kind: 'place' | 'errand'; title: string; status: string; source?: string; saved_by?: string
  deadline?: { minute: number; evidence: string } | null; hold_reason?: string | null
  video_place?: VideoPlace; video_title?: string; saved_at?: string
}
export type VideoPlace = {
  id: string; name: string; area: string; category: string; address: string; address_source: string
  address_source_title: string; evidence: string
  source: 'title' | 'description' | 'indexed_video' | 'scene' | 'episode_index' | 'visual_inference' | 'precomputed' | 'live_ai'
  evidence_url: string; map_url: string; verification_status?: Verification
  place_id?: string | null; latitude?: number | null; longitude?: number | null
  description?: string; scenes?: VideoScene[]; image?: PlaceImage | null
  /** 같은 이름의 지점이 여럿일 때 고를 수 있는 지도 장소 */
  choices?: { place_id: string; name: string; address: string }[]
  /** 사용자가 장면을 고치거나 뺀 장소 */
  edited?: boolean
}
/** 장소가 나오는 약 15초 구간. estimated면 이름이 언급된 시각부터 잡은 구간이라 장소가 보인다는 뜻이 아닙니다. */
export type VideoScene = {
  scene_id: string; start_sec: number; end_sec: number; duration_sec: number; thumbnail_sec: number
  short_clip: boolean; estimated: boolean; visual_evidence: string; confidence_level: 'high' | 'medium' | 'low' | null; clip_url: string | null
  /** 짧은 장면을 15초로 늘려 재생할 때, 장소가 실제로 보이는 시각 */
  visible_start_sec?: number; visible_end_sec?: number
  /** 사용자가 직접 정한 장면 */
  edited?: boolean
}
/** AI가 찾은 장면을 고치는 요청. scene_id 없이 fix를 보내면 장면을 새로 넣습니다. */
export type SceneEdit = {
  candidate_id: string; op: 'fix' | 'remove' | 'hide' | 'restore'; scene_id?: string; start_sec?: number; end_sec?: number
}
export type SceneEditResult = { analysis: VideoAnalysis; wish_updated: boolean; persisted: boolean | null }
/** video_frame: 그 장면의 실제 프레임, reference_photo: 관광지 참고 사진, video_thumbnail: 영상 전체의 대표 이미지 */
export type PlaceImage = { kind: 'video_frame' | 'reference_photo' | 'video_thumbnail'; url: string; credit: string }
export type AnalysisMode = 'precomputed' | 'live' | 'hybrid' | 'public_info'
export type VideoAnalysis = {
  id: string; url: string; title: string; video_id: string
  status: 'processing' | 'ready' | 'no_place' | 'error' | 'not_registered' | 'review_pending'
  candidates: VideoPlace[]; message?: string
  analysis_mode: AnalysisMode; result_source: 'precomputed' | 'live_ai' | 'public_info' | 'mock' | null
  dataset?: 'csv' | 'sample' | 'mock' | null; pending_scenes?: number
  /** 사용자가 영상에 없는 곳이라고 뺀 장소 */
  hidden_places?: { id: string; name: string }[]
  metrics?: {
    latency_ms: number; api_calls: number | null; db_lookup_ms?: number; input_tokens?: number; output_tokens?: number
    estimated_cost_usd?: number | null; model?: string; covered_sec?: number; failed_parts?: number; dropped?: number
    duration_sec?: number; analyzed_at?: string; cached?: boolean; scenes_incomplete?: boolean; dropped_names?: string[]
  }
}
export type ContentVideo = {
  content_id: string; video_id: string; video_url: string | null; video_title: string; duration_sec: number | null
  source_type: 'youtube' | 'file'; place_count: number; scenes: Record<ReviewStatus, number>
}
export type ContentLibrary = { mode: AnalysisMode; live_available: boolean; dataset: VideoAnalysis['dataset']; videos: ContentVideo[] }
export type ReviewStatus = 'pending' | 'verified' | 'rejected' | 'not_found'
export type ReviewScene = {
  scene_id: string; status: ReviewStatus; start_sec: number | null; end_sec: number | null; thumbnail_sec: number | null
  visual_evidence: string; confidence_level: string | null; localized_by: string; problems: string[]; clip_path: string | null
}
export type ReviewPlace = { place_id: string; place_name: string; category: string; scenes: ReviewScene[] }
// 장소 검증 상태. 분석 작업 상태(processing·ready·no_place·error)와는 별개입니다.
export type Verification = 'verified' | 'candidate' | 'ambiguous' | 'unknown' | 'error'
export type Clue = {
  type: 'sign' | 'caption' | 'speech' | 'landmark' | 'architecture' | 'terrain' | 'other'
    // 시각 위치 추론(풍경만 보고 추정)에서 쓰는 단서 종류
    | 'coast' | 'vegetation' | 'road' | 'infrastructure' | 'text'
  timestamp_sec: number | null; text: string; description: string
}
export type ScenePlace = VideoPlace & {
  region: string; place_id: string | null; latitude: number | null; longitude: number | null
  presence: 'shown' | 'mentioned' | 'earlier'; evidence_level: 'strong' | 'medium' | 'weak' | 'visual'; confidence_level: 'high' | 'medium' | 'low'
  // 풍경으로 추정한 위치의 범위(특정 장소·좁은 구역·시군)와 모델이 스스로 매긴 확신(참고용)
  geo_level?: 'spot' | 'area' | 'region'; model_confidence?: number
  verification_status: Verification; map_match: 'matched' | 'multiple' | 'none' | 'unavailable' | 'pending'
  evidence_items: Clue[]; reasoning: string; check_note?: string; verification_sources?: { url: string; title?: string }[]
}
export type SceneAnalysis = {
  id: string; analysis_mode: 'current_scene' | 'current_frame' | 'timeline'; video_id: string; url: string; title: string
  target_timestamp_sec: number; question: string; context?: { title?: string; chapter?: string }; snapshot_reason?: 'speech_started' | 'manual' | null
  status: 'processing' | 'ready' | 'no_place' | 'error'; verification_status: Verification
  candidates: ScenePlace[]; scene_summary?: string; observations?: Clue[]; message?: string | null
  analyzed_segments?: { level: number; start_sec: number; end_sec: number; fps: number }[]
  metrics?: {
    latency_ms: number; retry_count: number; api_calls: number; input_tokens: number | null; output_tokens: number | null
    estimated_cost_usd: number | null; model: string; policy_version: string; cache_hit: boolean
    geo_model?: string; geo_policy?: string
  }
  partial?: boolean; superseded?: boolean
  inference?: 'visual'; geo?: { state: 'done' | 'failed'; country?: string; found?: number }
  verification?: { state: 'pending' | 'done'; method: 'kakao' | 'web_search' | 'none' }
  analyzed_frames?: { time_sec: number }[]
  timeline_stop?: { start_sec: number; end_sec: number; place: string; moving: boolean; evidence_type: TimelineStop['evidence_type']; evidence_sec: number | null } | null
}
/** 영상에서 읽은 '언제 어디에 있었는지'. 추정이며 확인된 주소가 아닙니다. */
export type TimelineStop = {
  start_sec: number; end_sec: number; place: string; region: string; category: string; moving: boolean; named: boolean
  evidence: string; evidence_type: 'sign' | 'caption' | 'speech' | 'inferred'; evidence_sec: number | null
  /** 영상 구간 경계에서 앞 장소를 이어 붙인 추정(직접 본 근거 아님) */
  carried?: boolean
  /** '영덕 일대'처럼 지역만 알고 어느 곳인지는 모름 */
  region_only?: boolean
}
export type SceneTimeline = {
  video_id: string; status: 'processing' | 'ready' | 'partial' | 'error'; duration_sec: number; version: number
  chunks_total: number; chunks_done: number; failed: number[][]; limited: boolean; covered: number[][]
  segments: TimelineStop[]; mentioned: { name: string; time_sec: number | null }[]
  metrics: { api_calls: number; input_tokens: number; output_tokens: number; estimated_cost_usd: number | null; latency_ms: number; model: string; fps: number; chunk_sec: number; policy_version: string }
}
export type Snapshot = {
  round_id: string; seq: number; role: Role; items: Item[]
  notices: { id: string; item_id: string; message: string; minute: number }[]
  video_analysis?: VideoAnalysis | null
  scene_analysis?: SceneAnalysis | null
  scene_timeline?: SceneTimeline | null
}
export type VehicleSnapshot = Snapshot & {
  scene: Scene; clock: { day: number; minute: number; running: boolean; speed: number }; stopped: boolean
  promise: { minute: number } | null; margin_min: number; direct_eta: number; delay: number
  comparison: Candidate[]; proposal: Proposal | null; visit: Visit | null
  route_basis?: { origin: string; home: string; direct_min: number; measured_at: string } | null
}

export const demoAPI = '/api/gilmok/sessions'

export async function call<T>(path: string, { token, body, audio, signal }: {
  token?: string; body?: object; audio?: Blob; signal?: AbortSignal
} = {}): Promise<T> {
  const headers: Record<string, string> = {}
  if (token) headers.Authorization = `Bearer ${token}`
  if (audio || body) headers['Content-Type'] = audio ? 'application/octet-stream' : 'application/json'
  const response = await fetch(path, {
    method: audio || body ? 'POST' : 'GET', headers, signal, cache: 'no-store',
    body: audio ?? (body ? JSON.stringify(body) : undefined),
  })
  if (!response.ok) {
    const message: { detail?: unknown } = await response.json().catch(() => ({}))
    throw new Error(typeof message.detail === 'string' ? message.detail : `요청을 처리할 수 없어요. (${response.status})`)
  }
  return response.json() as Promise<T>
}

export function useRoom<T extends Snapshot>(id?: string, token?: string) {
  const [state, setState] = useState<T | null>(null)
  const [online, setOnline] = useState(false)
  const [error, setError] = useState('')
  const cursor = useRef<Pick<Snapshot, 'round_id' | 'seq'> | null>(null)

  useEffect(() => {
    setState(null)
    setOnline(false)
    setError('')
    cursor.current = null
    if (!id || !token) return
    const controller = new AbortController()
    const endpoint = `${demoAPI}/${id}`
    let socket: WebSocket | undefined
    let timer: ReturnType<typeof setTimeout> | undefined
    let delay = 250

    function connect() {
      const url = new URL(`${endpoint}/stream`, location.href)
      url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
      socket = new WebSocket(url)
      socket.onopen = () => socket?.send(JSON.stringify({ token, ...cursor.current }))
      socket.onmessage = ({ data }) => {
        const envelope = JSON.parse(data) as { type: string; state?: T }
        if (envelope.type !== 'snapshot' || !envelope.state) return
        const value = envelope.state
        cursor.current = { round_id: value.round_id, seq: value.seq }
        setState(value)
        setOnline(true)
        setError('')
        delay = 250
      }
      socket.onclose = () => {
        if (controller.signal.aborted) return
        setOnline(false)
        void call(endpoint, { token, signal: controller.signal }).then(() => {
          if (!controller.signal.aborted) timer = setTimeout(connect, delay)
          delay = Math.min(delay * 2, 4000)
        }).catch((failure: Error) => {
          if (controller.signal.aborted) return
          setError(failure.message)
          // A transient network failure can recover after the browser comes back online.
          if (failure instanceof TypeError) timer = setTimeout(connect, 4000)
        })
      }
    }

    connect()
    return () => {
      controller.abort()
      clearTimeout(timer)
      socket?.close()
    }
  }, [id, token])

  return { state, online, error }
}

export function time(value: number) {
  const minute = value % 1440
  return `${String(Math.floor(minute / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`
}

export function eta(range: [number, number]) {
  return range[0] === range[1] ? time(range[0]) : `${time(range[0])}–${time(range[1])}`
}
