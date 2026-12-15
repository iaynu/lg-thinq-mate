import { useCallback, useEffect, useReducer, useRef, useState, type RefObject } from 'react'
import { initialVoiceState, voiceReducer } from './state.ts'
import { checkBackend, VoiceSession, type BackendStatus, type VoiceEndpoint } from './session.ts'
import type { MicrophoneSettings } from './microphone.ts'

const IDLE_TIMEOUT_MS = 60_000
const ANNOUNCE_RETRY_MS = 4000

export function useVoice(audio: RefObject<HTMLAudioElement | null>, eventChannel?: string, endpoint?: VoiceEndpoint, greeting?: string,
  onSpeechStart?: () => void) {
  const [state, dispatch] = useReducer(voiceReducer, initialVoiceState)
  const phase = useRef(state.phase)
  const speechStarted = useRef(onSpeechStart)
  speechStarted.current = onSpeechStart
  const lines = useRef<string[]>([])
  const sentAt = useRef<number | null>(null)
  const [backend, setBackend] = useState<BackendStatus | null | undefined>()
  const [muted, setMuted] = useState(false)
  const [microphoneActive, setMicrophoneActive] = useState(false)
  const [microphoneSettings, setMicrophoneSettings] = useState<MicrophoneSettings | null>(null)
  const [agentConnected, setAgentConnected] = useState(false)
  const [confirmation, setConfirmation] = useState<string | null>(null)
  const [playbackBlocked, setPlaybackBlocked] = useState(false)
  const active = useRef<VoiceSession | null>(null)
  const logId = useRef(0)
  const muteSetting = useRef(false)
  const healthRequest = useRef<AbortController | null>(null)

  const refresh = useCallback(async () => {
    healthRequest.current?.abort()
    const controller = new AbortController()
    healthRequest.current = controller
    setBackend(undefined)
    const timeout = setTimeout(() => controller.abort('timeout'), 4000)
    try {
      const status = await checkBackend(controller.signal)
      if (healthRequest.current === controller) setBackend(status)
    } catch {
      if (healthRequest.current === controller) setBackend(null)
    } finally {
      clearTimeout(timeout)
      if (healthRequest.current === controller) healthRequest.current = null
    }
  }, [])

  const release = useCallback(() => {
    const session = active.current
    active.current = null
    session?.close()
    setMicrophoneActive(false)
    setMicrophoneSettings(null)
    setAgentConnected(false)
    setConfirmation(null)
  }, [])

  useEffect(() => {
    void refresh()
    const onPageHide = () => {
      release()
      dispatch({ type: 'phase', phase: 'idle' })
    }
    window.addEventListener('pagehide', onPageHide)
    return () => {
      window.removeEventListener('pagehide', onPageHide)
      const pending = healthRequest.current
      healthRequest.current = null
      pending?.abort()
      release()
    }
  }, [refresh, release])

  const log = useCallback((text: string, level: 'info' | 'error' = 'info') => {
    const time = new Date().toLocaleTimeString('ko-KR', { hour12: false })
    dispatch({ type: 'log', log: { id: ++logId.current, time, text, level } })
  }, [])

  async function connect(retry = false, wakeAudio?: string, quiet = false) {
    const element = audio.current
    if (!element || active.current) return
    sentAt.current = null
    setPlaybackBlocked(false)
    if (!retry) {
      setMuted(false)
      muteSetting.current = false
      dispatch({ type: 'start' })
      log(wakeAudio === undefined ? '음성 세션 연결 요청' : '로컬 호출어 감지 · 음성 세션 연결 요청')
    }

    function fail(message: string) {
      release()
      dispatch({ type: 'phase', phase: 'error', notice: message })
      log(message, 'error')
    }

    try {
      if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
        throw new Error('마이크를 사용하려면 localhost 또는 HTTPS에서 페이지를 열어 주세요.')
      }
      if (!window.RTCPeerConnection) throw new Error('이 브라우저는 WebRTC 연결을 지원하지 않습니다.')
      const toolNames = new Map<string, string>()
      const reportedOutputs = new Set<string>()
      const session = new VoiceSession(element, {
        event(event) {
          if (active.current !== session) return
          // 사용자가 말을 시작한 바로 그 순간을 알립니다. 발화가 끝나거나 답이 나올 때가 아닙니다.
          if (event.type === 'input_audio_buffer.speech_started') speechStarted.current?.()
          dispatch({ type: 'server', event, now: performance.now() })
          const item = event.item
          if (event.type === 'response.output_item.done' && item?.type === 'function_call' && item.name && item.call_id) {
            toolNames.set(item.call_id, item.name)
            log((session.agentMode === 'live' ? '팀 도구 요청 · ' : '모의 도구 요청 · ') + item.name)
          }
          if (event.type.startsWith('conversation.item.') && item?.type === 'function_call_output' &&
            item.call_id && item.output && !reportedOutputs.has(item.call_id)) {
            try {
              const result = JSON.parse(item.output)
              if (result.mode === 'mock' || result.mode === 'live') {
                reportedOutputs.add(item.call_id)
                const name = toolNames.get(item.call_id) ?? '여행 도구'
                const duration = typeof result.elapsed_ms === 'number' ? ' · ' + result.elapsed_ms + ' ms' : ''
                if (result.status === 'confirmation_required' && typeof result.data?.summary === 'string') {
                  setConfirmation(result.data.summary)
                  log('승인 대기 · ' + result.data.summary + duration)
                } else if (result.status === 'completed' || result.status === 'cancelled') {
                  if (name === 'confirm_pending_action' || name === 'cancel_pending_action') setConfirmation(null)
                  log(name + (result.status === 'cancelled' ? ' · 취소' : ' · 완료') + duration)
                } else if (result.status === 'error') {
                  if (result.error_code === 'action_not_found') setConfirmation(null)
                  log(name + ' · ' + (typeof result.data?.message === 'string' ? result.data.message : '실행 실패'), 'error')
                }
              }
            } catch {
              log('여행 도구 응답을 읽을 수 없습니다.', 'error')
            }
          }
          if (event.type === 'error' || (event.type === 'response.done' && event.response?.status === 'failed')) {
            log('OpenAI에서 음성 응답 오류를 반환했습니다.', 'error')
          }
        },
        disconnected() {
          if (active.current !== session) return
          if (retry) {
            fail('음성 연결이 끊겼습니다. 세션을 다시 시작해 주세요.')
            return
          }
          release()
          dispatch({ type: 'phase', phase: 'reconnecting', notice: '연결이 끊겨 새 세션에 연결하고 있습니다.' })
          log('연결이 끊겨 새 세션을 요청합니다.')
          void connect(true)
        },
        microphoneLost() {
          if (active.current === session) fail('마이크 연결이 끊겼습니다. 장치를 확인하고 다시 시작해 주세요.')
        },
        agentLost() {
          if (active.current !== session) return
          if (endpoint) {
            fail('자비스와 길목 회차의 연결이 끊겼어요. 다시 연결해 주세요.')
            return
          }
          setAgentConnected(false)
          setConfirmation(null)
          log('여행 도구 연결이 종료되어 일반 음성 대화로 전환했습니다.', 'error')
        },
        microphoneChanged(value, settings) {
          if (active.current !== session) return
          setMicrophoneActive(value)
          setMicrophoneSettings(settings ?? null)
        },
        playbackBlocked(blocked) {
          if (active.current === session) setPlaybackBlocked(blocked)
        },
      })
      active.current = session

      try {
        await session.open(muteSetting.current, wakeAudio, eventChannel, endpoint)
      } catch (error) {
        if (active.current !== session) return
        throw error
      }
      if (active.current !== session) return
      // 사용자가 직접 연 세션에서는 자비스가 먼저 말을 겁니다. 호출어와 능동 알림은 각자 첫 마디가 있습니다.
      if (greeting && !retry && !quiet && wakeAudio === undefined) lines.current.unshift(greeting)
      dispatch({
        type: 'phase',
        phase: 'ready',
        notice: retry ? '새 세션에 연결되었습니다. 이어서 말할 때 필요한 맥락을 다시 알려 주세요.' : undefined,
      })
      log(retry ? '새 WebRTC 세션 연결 완료' : 'WebRTC 음성 연결 완료')
      setAgentConnected(session.agentConnected)
      log(session.agentConnected ? (endpoint ? '길목 회차 연결 완료' : session.agentMode === 'live' ? '팀 여행 도구 연결 완료' : '모의 여행 도구 연결 완료') : '여행 도구를 연결할 수 없습니다.',
        session.agentConnected ? 'info' : 'error')
      if (wakeAudio === '') session.greetAfterWake()
    } catch (error) {
      const message = error instanceof Error && !(error instanceof DOMException)
        ? error.message
        : '음성 연결을 시작할 수 없습니다.'
      fail(message)
    }
  }

  const stop = useCallback((idle = false) => {
    release()
    setMuted(false)
    muteSetting.current = false
    setPlaybackBlocked(false)
    dispatch({ type: 'phase', phase: 'idle', notice: idle ? '60초 동안 발화가 없어 음성 세션을 종료했습니다.' : undefined })
    log(idle ? '발화 없음 · 음성 세션 종료' : '음성 세션 종료')
  }, [log, release])

  useEffect(() => {
    if (state.phase !== 'ready') return
    const timeout = setTimeout(() => stop(true), IDLE_TIMEOUT_MS)
    return () => clearTimeout(timeout)
  }, [state.phase, stop])

  useEffect(() => {
    if (!confirmation) return
    const timeout = setTimeout(() => setConfirmation(null), IDLE_TIMEOUT_MS)
    return () => clearTimeout(timeout)
  }, [confirmation])

  // 자비스가 듣거나 말하는 중에는 안내를 모아 두었다가 청취 대기로 돌아오면 한 번에 말합니다.
  const flush = useCallback(() => {
    if (phase.current !== 'ready' || !lines.current.length) return
    if (sentAt.current !== null && performance.now() - sentAt.current < ANNOUNCE_RETRY_MS) return
    const batch = lines.current.slice(0, 4)
    if (!active.current?.say(batch.join(' '))) return
    lines.current.splice(0, batch.length)
    sentAt.current = performance.now()
  }, [])

  phase.current = state.phase
  useEffect(() => {
    if (state.phase !== 'ready') {
      sentAt.current = null
      if (state.phase === 'idle' || state.phase === 'error' || state.phase === 'reconnecting') lines.current = []
      return
    }
    flush()
    const timer = setInterval(flush, ANNOUNCE_RETRY_MS + 200)
    return () => clearInterval(timer)
  }, [state.phase, flush])

  const announce = useCallback((text: string) => {
    const line = text.replace(/\s+/g, ' ').trim().slice(0, 300)
    if (!active.current || !line) return false
    lines.current.push(line)
    if (lines.current.length > 8) lines.current.shift()
    flush()
    return true
  }, [flush])

  function toggleMute() {
    const next = !muteSetting.current
    muteSetting.current = next
    active.current?.setMuted(next)
    setMuted(next)
  }

  const level = useCallback((output: boolean) => active.current?.level(output) ?? 0, [])
  const spectrum = useCallback(
    (output: boolean, bins: Uint8Array<ArrayBuffer>) => active.current?.spectrum(output, bins) ?? false, [])
  const play = () => void active.current?.play()
  return {
    state, backend, muted, microphoneActive, microphoneSettings, playbackBlocked, agentConnected, confirmation, refresh,
    start: () => void connect(),
    startQuietly: () => void connect(false, undefined, true),
    startFromWake: (audio: string) => void connect(false, audio),
    announce,
    notify: (eventId: string) => active.current?.notify(eventId) ?? Promise.resolve(false),
    stop: () => stop(),
    toggleMute, level, spectrum, play,
  }
}
