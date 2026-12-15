import { useCallback, useEffect, useRef, useState } from 'react'
import { clipStep, playerState, type ClipPhase } from './playback'
import { loadAPI, pauseOthers, playerErrors, register, type Player } from './youtube'

const POLL_MS = 200
const MEASURE_TIMEOUT_MS = 12_000
const START_TIMEOUT_MS = 12_000
const DUCKED_VOLUME = 15

/** 재생할 장소 구간. file이 있으면 권한이 있는 영상에서 미리 잘라 둔 클립입니다. */
export type Clip = { key: string; videoId: string; name: string; start: number; end: number; file: string | null }
export type ClipStatus = 'idle' | 'loading' | 'playing' | 'paused' | 'ended'

/**
 * 장소 구간만 재생하는 플레이어. 재생 위치를 서버에 알리지 않으므로 영상 동선 분석(유료)을 일으키지 않습니다.
 * 카드를 누를 때마다 구간 처음부터 다시 재생하고, 구간 끝에서 멈춥니다.
 */
export function useClipPlayer(ducked: boolean) {
  const frame = useRef<HTMLDivElement>(null)
  const media = useRef<HTMLVideoElement>(null)
  const player = useRef<Promise<Player> | null>(null)
  const ready = useRef<Player | null>(null)
  const current = useRef<Clip | null>(null)
  const phase = useRef<ClipPhase>('done')
  const release = useRef<(() => void) | null>(null)
  const volume = useRef<number | null>(null)
  const request = useRef(0)
  const startBy = useRef<number | null>(null)
  const [clip, setClip] = useState<Clip | null>(null)
  const [opened, setOpened] = useState(false)
  const [status, setStatus] = useState<ClipStatus>('idle')
  const [position, setPosition] = useState(0)
  const [error, setError] = useState('')

  const ensure = useCallback(() => {
    player.current ??= loadAPI().then((youtube) => new Promise<Player>((resolve, reject) => {
      const host = frame.current
      if (!host) { reject(new Error('플레이어를 열 수 없어요.')); return }
      const mount = document.createElement('div')
      host.replaceChildren(mount)
      const created = new youtube.Player(mount, {
        width: '100%', height: '100%', playerVars: { playsinline: 1, rel: 0, origin: location.origin },
        events: {
          onReady: () => { ready.current = created; release.current = register(created); resolve(created) },
          onError: ({ data }) => { setStatus('idle'); setError(playerErrors[data] ?? '영상을 재생하지 못했어요.') },
        },
      })
    }))
    const opening = player.current
    opening.catch(() => { if (player.current === opening) player.current = null })
    return opening
  }, [])

  useEffect(() => {
    const host = frame.current
    return () => {
      release.current?.()
      try { ready.current?.destroy() } catch { /* 이미 정리된 플레이어 */ }
      ready.current = null
      player.current = null
      host?.replaceChildren()
    }
  }, [])

  // YouTube 구간 감시. 파일 클립은 이미 잘려 있어 video 요소의 이벤트만 씁니다.
  useEffect(() => {
    const timer = setInterval(() => {
      const youtube = ready.current
      const target = current.current
      if (!youtube || !target || target.file) return
      try {
        const time = youtube.getCurrentTime()
        const state = playerState(youtube.getPlayerState())
        const next = clipStep(phase.current, target, time, state)
        phase.current = next.phase
        if (next.command === 'pause') youtube.pauseVideo()
        if (next.command === 'replay') { youtube.seekTo(target.start, true); youtube.playVideo() }
        if (next.phase === 'loading') {
          // 자동재생 차단이나 네트워크 문제로 시작되지 않으면 계속 기다리게 두지 않고 알립니다.
          if (startBy.current != null && performance.now() > startBy.current) {
            startBy.current = null
            setStatus('idle')
            setError('영상이 시작되지 않고 있어요. 다시 재생하거나 YouTube에서 이 장면을 열어 주세요.')
          }
          return
        }
        if (startBy.current != null || state === 'playing') { startBy.current = null; setError('') }
        setPosition(Math.min(Math.max(time - target.start, 0), target.end - target.start))
        setStatus(next.phase !== 'running' ? 'ended' : state === 'playing' ? 'playing' : state === 'paused' ? 'paused' : 'loading')
      } catch { /* 플레이어가 준비 중 */ }
    }, POLL_MS)
    return () => clearInterval(timer)
  }, [])

  // 자비스가 듣거나 말하는 동안에는 소리를 낮춥니다.
  useEffect(() => {
    const youtube = ready.current
    if (media.current) media.current.volume = ducked ? DUCKED_VOLUME / 100 : 1
    if (!youtube) return
    try {
      if (ducked && volume.current === null) {
        volume.current = youtube.getVolume()
        youtube.setVolume(Math.min(volume.current, DUCKED_VOLUME))
      } else if (!ducked && volume.current !== null) {
        youtube.setVolume(volume.current)
        volume.current = null
      }
    } catch { /* 플레이어가 준비 중 */ }
  }, [ducked, status])

  const play = useCallback(async (target: Clip) => {
    const turn = ++request.current
    current.current = target
    phase.current = 'loading'
    startBy.current = null
    setClip(target)
    setOpened(true)
    setError('')
    setPosition(0)
    setStatus('loading')
    if (target.file) {
      try { ready.current?.pauseVideo() } catch { /* 준비 중 */ }
      const element = media.current
      if (!element) return
      pauseOthers(null)
      if (element.getAttribute('src') !== target.file) element.src = target.file
      element.currentTime = 0
      await element.play().catch(() => { if (turn === request.current) setStatus('paused') })
      return
    }
    media.current?.pause()
    try {
      const youtube = await ensure()
      if (turn !== request.current) return  // 준비되는 동안 다른 카드를 골랐습니다.
      pauseOthers(youtube)
      startBy.current = performance.now() + START_TIMEOUT_MS
      youtube.loadVideoById({ videoId: target.videoId, startSeconds: target.start, endSeconds: target.end })
    } catch (failure) {
      if (turn !== request.current) return
      setStatus('idle')
      setError(failure instanceof Error ? failure.message : '영상을 재생하지 못했어요.')
    }
  }, [ensure])

  const reset = useCallback(() => {
    request.current++
    current.current = null
    phase.current = 'done'
    media.current?.pause()
    setClip(null)
    setError('')
    setPosition(0)
    setStatus('idle')
    return request.current
  }, [])

  /** 영상을 재생하지 않고 화면에 올려 둡니다. */
  const cue = useCallback(async (videoId: string) => {
    const turn = reset()
    setOpened(true)
    try {
      const youtube = await ensure()
      if (turn === request.current) youtube.cueVideoById({ videoId })
    } catch (failure) {
      if (turn === request.current) setError(failure instanceof Error ? failure.message : '영상을 열지 못했어요.')
    }
  }, [ensure, reset])

  /** 구간을 정하지 않고 재생합니다. 사용자가 영상을 자유롭게 넘겨 보며 장면을 찾을 때 씁니다. */
  const browse = useCallback(async (videoId: string, at: number) => {
    const turn = reset()
    setOpened(true)
    try {
      const youtube = await ensure()
      if (turn !== request.current) return
      pauseOthers(youtube)
      youtube.loadVideoById({ videoId, startSeconds: at })
    } catch (failure) {
      if (turn === request.current) setError(failure instanceof Error ? failure.message : '영상을 열지 못했어요.')
    }
  }, [ensure, reset])

  /** 플레이어가 지금 보여 주는 시각(초). 아직 그 영상을 열지 않았으면 null입니다. */
  const now = useCallback((videoId: string): number | null => {
    try {
      const youtube = ready.current
      return youtube && youtube.getVideoData().video_id === videoId ? youtube.getCurrentTime() : null
    } catch { return null }
  }, [])

  /** 영상 길이는 재생을 시작해야 알 수 있어, 재생하면서 읽습니다. 못 읽으면 null입니다. */
  const measure = useCallback(async (videoId: string): Promise<number | null> => {
    const turn = reset()
    setOpened(true)
    try {
      const youtube = await ensure()
      if (turn !== request.current) return null
      pauseOthers(youtube)
      youtube.loadVideoById({ videoId })
      const limit = performance.now() + MEASURE_TIMEOUT_MS
      while (performance.now() < limit && turn === request.current) {
        await new Promise((resolve) => setTimeout(resolve, POLL_MS))
        if (youtube.getVideoData().video_id === videoId && youtube.getDuration() > 0 && playerState(youtube.getPlayerState()) === 'playing') {
          youtube.pauseVideo()
          return youtube.getDuration()
        }
      }
    } catch (failure) {
      if (turn === request.current) setError(failure instanceof Error ? failure.message : '영상을 열지 못했어요.')
    }
    return null
  }, [ensure, reset])

  function toggle() {
    const target = current.current
    if (!target) return
    if (status === 'ended' || status === 'idle') { void play(target); return }
    if (target.file) {
      if (status === 'playing') media.current?.pause()
      else void media.current?.play().catch(() => undefined)
      return
    }
    try {
      if (status === 'playing') ready.current?.pauseVideo()
      else ready.current?.playVideo()
    } catch { /* 플레이어가 준비 중 */ }
  }

  return {
    frame, media, clip, opened, status, position, error, play, cue, browse, now, measure, toggle,
    /** 파일 클립(video 요소)의 상태를 같은 모양으로 맞춥니다. */
    fileEvents: {
      onPlaying: () => { if (current.current?.file) setStatus('playing') },
      onPause: () => { if (current.current?.file) setStatus((before) => before === 'ended' ? before : 'paused') },
      onEnded: () => { if (current.current?.file) setStatus('ended') },
      onTimeUpdate: () => { if (current.current?.file && media.current) setPosition(media.current.currentTime) },
      onError: () => { if (current.current?.file) { setStatus('idle'); setError('저장된 클립을 재생하지 못했어요.') } },
    },
  }
}
