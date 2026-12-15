import { useCallback, useEffect, useRef, useState } from 'react'
import { playerState, shouldReport, type PlaybackSnapshot, type Reading, type SnapshotReason } from './playback'
import { loadAPI, playerErrors, register, type Player } from './youtube'

const POLL_MS = 500
const DUCKED_VOLUME = 15
type Report = (reading: Reading | null, snapshot?: SnapshotReason) => Promise<PlaybackSnapshot | null>

/**
 * Playback Context Manager. 공식 YouTube IFrame 플레이어를 띄우고 재생 위치를 읽어 서버에 알립니다.
 * 영상 프레임이나 소리는 읽지 않으며, 읽는 값은 영상 ID·제목·재생 시각·상태뿐입니다.
 */
export function usePlaybackContext(report: Report, ducked: boolean) {
  const frame = useRef<HTMLDivElement>(null)
  const player = useRef<Player | null>(null)
  const sent = useRef<{ reading: Reading; at: number } | null>(null)
  const volume = useRef<number | null>(null)
  const send = useRef(report)
  const [video, setVideo] = useState<{ id: string; start: number } | null>(null)
  const [reading, setReading] = useState<Reading | null>(null)
  const [error, setError] = useState('')
  send.current = report
  // 회차가 바뀌면 서버가 재생 위치를 잊으므로 다음 확인 때 다시 알립니다.
  useEffect(() => { sent.current = null }, [report])

  /** 플레이어의 지금 값을 그 자리에서 읽습니다. 질문 시점은 이 값으로 고정됩니다. */
  const read = useCallback((): Reading | null => {
    const current = player.current
    if (!current) return null
    try {
      const data = current.getVideoData()
      const duration = current.getDuration()
      if (!data.video_id) return null
      return {
        video_id: data.video_id, title: (data.title ?? '').slice(0, 200),
        current_time_sec: Math.round(current.getCurrentTime() * 10) / 10,
        duration_sec: duration > 0 ? Math.round(duration * 10) / 10 : null,
        player_state: playerState(current.getPlayerState()), playback_rate: current.getPlaybackRate() || 1,
      }
    } catch {
      return null  // 플레이어가 아직 준비되지 않았습니다.
    }
  }, [])

  const push = useCallback((value: Reading, snapshot?: SnapshotReason) => {
    sent.current = { reading: value, at: performance.now() }
    return send.current(value, snapshot)
  }, [])

  useEffect(() => {
    const host = frame.current
    if (!video || !host) return
    let closed = false
    let timer: ReturnType<typeof setInterval> | undefined
    let release: (() => void) | undefined
    // API가 이 요소를 iframe으로 바꾸므로 React가 관리하지 않는 자식 요소를 넘깁니다.
    const mount = document.createElement('div')
    host.replaceChildren(mount)
    setError('')
    setReading(null)
    sent.current = null

    void loadAPI().then((youtube) => {
      if (closed) return
      const created = new youtube.Player(mount, {
        videoId: video.id, width: '100%', height: '100%',
        // 사용자가 '영상 열기'를 눌러 연 것이므로 바로 재생합니다. 브라우저가 막으면 플레이어의 재생 버튼을 누르면 됩니다.
        playerVars: { autoplay: 1, playsinline: 1, rel: 0, start: video.start, origin: location.origin },
        events: {
          onReady: () => {
            if (closed) return
            player.current = created
            release = register(created)
            timer = setInterval(() => {
              const now = read()
              if (!now) return
              setReading((before) => before && before.player_state === now.player_state && before.title === now.title &&
                Math.floor(before.current_time_sec) === Math.floor(now.current_time_sec) ? before : now)
              const last = sent.current
              if (shouldReport(last?.reading ?? null, now, last ? performance.now() - last.at : 0)) {
                void push(now).catch(() => { sent.current = null })
              }
            }, POLL_MS)
          },
          onError: ({ data }) => { if (!closed) setError(playerErrors[data] ?? '영상을 재생하지 못했어요.') },
        },
      })
    }).catch((failure: Error) => { if (!closed) setError(failure.message) })

    return () => {
      closed = true
      clearInterval(timer)
      release?.()
      try { player.current?.destroy() } catch { /* 이미 정리된 플레이어 */ }
      player.current = null
      volume.current = null
      host.replaceChildren()
      void send.current(null).catch(() => undefined)
    }
  }, [video, read, push])

  // 자비스가 듣거나 말하는 동안에는 영상 소리를 낮추고, 끝나면 원래 음량으로 되돌립니다.
  useEffect(() => {
    const current = player.current
    if (!current || !reading) return
    try {
      if (ducked && volume.current === null) {
        volume.current = current.getVolume()
        current.setVolume(Math.min(volume.current, DUCKED_VOLUME))
      } else if (!ducked && volume.current !== null) {
        current.setVolume(volume.current)
        volume.current = null
      }
    } catch { /* 플레이어가 닫히는 중 */ }
  }, [ducked, reading])

  const capture = useCallback(async (reason: SnapshotReason) => {
    const now = read()
    return now ? push(now, reason) : null
  }, [read, push])

  return {
    frame, video, reading, error, capture, read,
    /** 동선 목록에서 고른 장면으로 이동합니다. */
    seek: useCallback((seconds: number) => {
      try { player.current?.seekTo(seconds, true); player.current?.playVideo() } catch { /* 플레이어가 준비 중 */ }
    }, []),
    open: useCallback((id: string, start = 0) => setVideo({ id, start }), []),
    close: useCallback(() => setVideo(null), []),
  }
}
