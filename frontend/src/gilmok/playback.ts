// 재생 맥락: 사용자가 지금 어떤 영상의 몇 초를 보고 있는지. 영상 화면이나 소리는 다루지 않습니다.

export type PlayerState = 'unstarted' | 'playing' | 'paused' | 'buffering' | 'ended' | 'cued'
export type SnapshotReason = 'speech_started' | 'manual'

/** 플레이어에서 방금 읽은 값 */
export type Reading = {
  video_id: string; title: string; current_time_sec: number; duration_sec: number | null
  player_state: PlayerState; playback_rate: number
}

/** 서버가 회차에 기록한 재생 맥락 */
export type PlaybackContext = Reading & {
  video_url: string; device_id: string; room_id: string; round_id: string; captured_at: string | null
}
export type PlaybackSnapshot = PlaybackContext & { id: string; reason: SnapshotReason }

const HEARTBEAT_MS = 5000
const SEEK_TOLERANCE_SEC = 2
const hosts = new Set(['youtube.com', 'www.youtube.com', 'm.youtube.com'])
const states: Record<number, PlayerState> = { [-1]: 'unstarted', 0: 'ended', 1: 'playing', 2: 'paused', 3: 'buffering', 5: 'cued' }

function parsed(input: string) {
  try {
    const url = new URL(input.trim())
    return url.protocol === 'https:' && !url.username && !url.password && !url.port ? url : null
  } catch {
    return null
  }
}

/** 서버의 video_id()와 같은 규칙으로 공개 YouTube 링크에서 영상 ID를 꺼냅니다. */
export function parseVideoId(input: string): string | null {
  const url = parsed(input)
  if (!url) return null
  let id = ''
  if (url.hostname === 'youtu.be') id = url.pathname.replace(/^\/+|\/+$/g, '')
  else if (hosts.has(url.hostname)) {
    if (url.pathname === '/watch') id = url.searchParams.get('v') ?? ''
    else {
      const [prefix, rest = ''] = url.pathname.replace(/^\/+|\/+$/g, '').split('/')
      if (prefix !== 'shorts' && prefix !== 'live') return null
      id = rest
    }
  }
  return /^[A-Za-z0-9_-]{11}$/.test(id) ? id : null
}

/** 링크의 t=90, t=1m30s, start=90을 초로 바꿉니다. */
export function startSeconds(input: string): number {
  const value = parsed(input)?.searchParams
  const text = value?.get('t') ?? value?.get('start') ?? ''
  if (/^\d+s?$/.test(text)) return parseInt(text, 10)
  const parts = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/.exec(text)
  if (!text || !parts) return 0
  return Number(parts[1] ?? 0) * 3600 + Number(parts[2] ?? 0) * 60 + Number(parts[3] ?? 0)
}

export function playerState(code: number): PlayerState {
  return states[code] ?? 'unstarted'
}

/** 185 → "3:05", 3725 → "1:02:05" */
export function stamp(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const rest = String(total % 60).padStart(2, '0')
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${rest}` : `${minutes}:${rest}`
}

/** 마지막 보고 뒤 그대로 재생됐다면 지금 있어야 할 위치 */
export function expectedTime(last: Reading, elapsedMs: number): number {
  return last.current_time_sec + (last.player_state === 'playing' ? (elapsedMs / 1000) * last.playback_rate : 0)
}

/**
 * 서버에 재생 위치를 다시 알릴지 정합니다.
 * 영상·상태·배속이 바뀌거나 사용자가 탐색했을 때는 바로, 재생 중에는 5초마다 알립니다.
 */
export function shouldReport(last: Reading | null, now: Reading, elapsedMs: number): boolean {
  if (!last) return true
  if (last.video_id !== now.video_id || last.player_state !== now.player_state || last.title !== now.title ||
    last.playback_rate !== now.playback_rate) return true
  if (Math.abs(now.current_time_sec - expectedTime(last, elapsedMs)) > SEEK_TOLERANCE_SEC) return true
  return now.player_state === 'playing' && elapsedMs >= HEARTBEAT_MS
}

const pointing = /(여기|저기|거기|이곳|저곳|이\s*장면|이\s*화면|화면|지금|방금|이\s*(가게|식당|건물|역|카페|동네|거리|곳))/
const asking = /(어디|어딘|무슨|무엇|뭐|이름)/
const unrelated = /(몇\s*시|도착|귀가|저장한|찜한|부탁)/

/** "여기 어디야?"처럼 지금 화면의 장소를 묻는 말인지. 음성 도구(3단계)가 연결되기 전까지 쓰는 간단한 판별입니다. */
export function isPlaceQuestion(text: string): boolean {
  const line = text.replace(/\s+/g, ' ').trim()
  return pointing.test(line) && asking.test(line) && !unrelated.test(line)
}

/** 지금 재생 위치가 속한 동선 항목의 순번. 장소가 비어 있는 구간은 건너뜁니다. */
export function stopIndexAt(stops: { start_sec: number; end_sec: number; place: string }[], time: number): number {
  for (let index = stops.length - 1; index >= 0; index--) {
    const stop = stops[index]
    if (stop.place && stop.start_sec <= time && time <= stop.end_sec) return index
  }
  return -1
}

/**
 * 장소 구간 재생의 단계.
 * loading: 구간으로 이동 중, running: 구간 안에서 재생 중, stopping: 끝에 닿아 멈추는 중, done: 멈춤
 */
export type ClipPhase = 'loading' | 'running' | 'stopping' | 'done'
const CLIP_SLACK_SEC = 1.5

/**
 * 플레이어의 지금 값으로 다음 단계와 할 일을 정합니다. endSeconds는 사용자가 탐색하면 풀릴 수 있어 위치도 직접 확인합니다.
 * 구간이 끝난 뒤 플레이어의 재생 버튼을 누르거나 구간 앞으로 이동하면 구간 처음부터 다시 재생합니다.
 */
export function clipStep(phase: ClipPhase, clip: { start: number; end: number }, time: number, state: PlayerState):
  { phase: ClipPhase; command: 'pause' | 'replay' | null } {
  const playing = state === 'playing'
  if (phase === 'loading') {
    return { phase: playing && time >= clip.start - CLIP_SLACK_SEC && time < clip.end ? 'running' : 'loading', command: null }
  }
  if (phase === 'running') {
    if (state === 'ended') return { phase: 'done', command: null }
    if (time >= clip.end) return { phase: 'stopping', command: 'pause' }
    if (playing && time < clip.start - CLIP_SLACK_SEC) return { phase: 'loading', command: 'replay' }
    return { phase, command: null }
  }
  if (phase === 'stopping') return playing ? { phase, command: 'pause' } : { phase: 'done', command: null }
  return playing ? { phase: 'loading', command: 'replay' } : { phase, command: null }
}

/** 검수 입력값 "1:05", "65", "1:05.5"를 초로 바꿉니다. 읽을 수 없으면 null입니다. */
export function clockSeconds(text: string): number | null {
  const parts = text.trim().split(':')
  if (parts.length > 3 || parts.some((part) => !/^\d+(\.\d+)?$/.test(part))) return null
  return parts.reduce((total, part) => total * 60 + Number(part), 0)
}

/** 65.5 → "1:05.5". 소수 첫째 자리까지 남겨 검수 화면에서 값이 바뀌지 않게 합니다. */
export function clockText(value: number | null): string {
  if (value == null) return ''
  const tenths = Math.round(value * 10)
  const rest = (tenths % 600) / 10
  return `${Math.floor(tenths / 600)}:${rest < 10 ? '0' : ''}${rest}`
}

/** 지금 보는 시각부터 15초. 영상 끝에 닿으면 앞으로 당겨 15초를 채웁니다. */
export function editWindow(time: number, duration: number | null): { start: number; end: number } {
  const round = (value: number) => Math.round(value * 10) / 10
  const end = duration == null ? time + 15 : Math.min(time + 15, duration)
  // 길이는 올림하지 않아야 서버의 영상 길이 검사를 넘지 않습니다.
  const last = duration == null ? round(end) : Math.floor(end * 10) / 10
  return { start: Math.max(0, round(last - 15)), end: last }
}
