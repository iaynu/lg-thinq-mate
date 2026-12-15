// YouTube IFrame Player API 중 이 화면이 쓰는 부분만 선언합니다.
export type Player = {
  getCurrentTime(): number; getDuration(): number; getPlayerState(): number; getPlaybackRate(): number
  getVideoData(): { video_id?: string; title?: string }
  getVolume(): number; setVolume(volume: number): void; destroy(): void
  seekTo(seconds: number, allowSeekAhead: boolean): void; playVideo(): void; pauseVideo(): void
  loadVideoById(video: { videoId: string; startSeconds?: number; endSeconds?: number }): void
  cueVideoById(video: { videoId: string; startSeconds?: number }): void
}
type PlayerAPI = {
  Player: new (element: HTMLElement, options: {
    videoId?: string; width: string; height: string
    playerVars: Record<string, string | number>
    events: { onReady?: () => void; onError?: (event: { data: number }) => void }
  }) => Player
}
declare global {
  interface Window { YT?: PlayerAPI; onYouTubeIframeAPIReady?: () => void }
}

export const playerErrors: Record<number, string> = {
  2: '영상 주소를 다시 확인해 주세요.',
  5: '이 브라우저에서 재생할 수 없는 영상이에요.',
  100: '삭제됐거나 비공개인 영상이에요.',
  101: '이 영상은 다른 사이트에서 재생할 수 없게 설정돼 있어요.',
  150: '이 영상은 다른 사이트에서 재생할 수 없게 설정돼 있어요.',
}
let api: Promise<PlayerAPI> | null = null

export function loadAPI(): Promise<PlayerAPI> {
  if (window.YT?.Player) return Promise.resolve(window.YT)
  api ??= new Promise<PlayerAPI>((resolve, reject) => {
    const previous = window.onYouTubeIframeAPIReady
    const timeout = setTimeout(() => reject(new Error('YouTube 플레이어를 불러오지 못했어요. 네트워크를 확인해 주세요.')), 12_000)
    window.onYouTubeIframeAPIReady = () => {
      previous?.()
      clearTimeout(timeout)
      if (window.YT) resolve(window.YT)
    }
    const script = document.createElement('script')
    script.src = 'https://www.youtube.com/iframe_api'
    script.async = true
    script.onerror = () => {
      clearTimeout(timeout)
      reject(new Error('YouTube 플레이어를 불러오지 못했어요. 네트워크를 확인해 주세요.'))
    }
    document.head.append(script)
  })
  // 실패한 뒤 다시 열면 새로 시도합니다.
  api.catch(() => { api = null })
  return api
}

const players = new Set<Player>()

/** 화면에 플레이어가 둘이라, 한쪽을 재생하면 나머지는 멈춥니다. */
export function register(player: Player) {
  players.add(player)
  return () => { players.delete(player) }
}
export function pauseOthers(current: Player | null) {
  for (const player of players) {
    if (player === current) continue
    try { player.pauseVideo() } catch { /* 준비 중이거나 닫히는 플레이어 */ }
  }
}
