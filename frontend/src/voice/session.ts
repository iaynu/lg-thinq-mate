import { readRealtimeEvent, type RealtimeEvent } from './state.ts'
import { openMicrophone, type MicrophoneSettings } from './microphone.ts'

export type BackendStatus = { api_key_configured: boolean; model: string; wake_available?: boolean; wake_word?: string; agent_mode?: 'mock' | 'live' }
export type VoiceEndpoint = { url: string; token: string }
type SessionCallbacks = {
  event: (event: RealtimeEvent) => void
  disconnected: () => void
  microphoneChanged: (active: boolean, settings?: MicrophoneSettings) => void
  microphoneLost: () => void
  agentLost: () => void
  playbackBlocked: (blocked: boolean) => void
}

export async function checkBackend(signal?: AbortSignal): Promise<BackendStatus> {
  const response = await fetch('/api/health', { cache: 'no-store', signal })
  if (!response.ok) throw new Error('FastAPI 서버에 연결할 수 없습니다.')
  const status = await response.json()
  if (typeof status?.api_key_configured !== 'boolean' || typeof status?.model !== 'string') {
    throw new Error('FastAPI 서버의 상태 응답을 확인할 수 없습니다.')
  }
  return status
}

export class VoiceSession {
  private readonly controller = new AbortController()
  private readonly peer = new RTCPeerConnection()
  private readonly channel = this.peer.createDataChannel('oai-events')
  private microphone: MediaStream | null = null
  private disconnectTimer: ReturnType<typeof setTimeout> | undefined
  private context: AudioContext | null = null
  private inputAnalyser: AnalyserNode | null = null
  private outputAnalyser: AnalyserNode | null = null
  private replayTrack: MediaStreamTrack | null = null
  private replaySource: AudioBufferSourceNode | null = null
  private connected = false
  private agentToken: string | null = null
  agentMode: 'mock' | 'live' = 'mock'
  private readonly samples = new Uint8Array(256)

  constructor(private audio: HTMLAudioElement, private callbacks: SessionCallbacks) {
    this.peer.ontrack = ({ track, streams }) => {
      if (track.kind !== 'audio') return
      const stream = streams[0] ?? new MediaStream([track])
      this.audio.srcObject = stream
      this.outputAnalyser = this.analyse(stream)
      void this.play()
    }
    this.channel.onmessage = ({ data }) => {
      const event = readRealtimeEvent(data)
      if (event) this.callbacks.event(event)
      if (event?.type === 'input_audio_buffer.committed' && this.agentToken) {
        void this.checkAgent(this.agentToken)
      }
    }
    this.channel.onclose = () => {
      if (this.connected) this.callbacks.disconnected()
    }
    this.peer.onconnectionstatechange = () => {
      clearTimeout(this.disconnectTimer)
      if (!this.connected) return
      if (this.peer.connectionState === 'failed') this.callbacks.disconnected()
      if (this.peer.connectionState === 'disconnected') {
        this.disconnectTimer = setTimeout(() => this.callbacks.disconnected(), 2000)
      }
    }
  }

  async open(muted: boolean, wakeAudio?: string, eventChannel?: string, endpoint?: VoiceEndpoint): Promise<void> {
    const signal = this.controller.signal
    try {
      this.context = new AudioContext()
      void this.context.resume().catch(() => undefined)
    } catch {
      this.context = null
    }
    const stream = await openMicrophone(signal)
    this.microphone = stream
    const track = stream.getAudioTracks()[0]
    if (!track) throw new Error('마이크 오디오 트랙을 찾지 못했습니다.')
    this.setMuted(muted)
    track.onended = this.callbacks.microphoneLost
    this.inputAnalyser = this.analyse(stream)
    const outgoing = wakeAudio ? this.prepareWakeAudio(wakeAudio) : stream
    const sender = this.peer.addTrack(outgoing.getAudioTracks()[0], outgoing)

    const timeout = setTimeout(() => this.controller.abort(new Error('WebRTC 연결 시간이 초과되었습니다.')), 25000)
    try {
      const offer = await this.peer.createOffer()
      await this.peer.setLocalDescription(offer)
      if (!offer.sdp) throw new Error('WebRTC 연결 요청을 만들 수 없습니다.')

      let response: Response
      try {
        const headers: Record<string, string> = { 'Content-Type': 'application/sdp' }
        if (eventChannel) headers['X-Jarvis-Event-Channel'] = eventChannel
        if (endpoint) headers.Authorization = `Bearer ${endpoint.token}`
        response = await fetch(endpoint?.url ?? '/api/realtime/session', {
          method: 'POST',
          headers,
          body: offer.sdp,
          signal,
        })
      } catch {
        signal.throwIfAborted()
        throw new Error('FastAPI 서버에 연결할 수 없습니다.')
      }
      if (!response.ok) {
        const { detail } = await response.json().catch(() => ({}))
        throw new Error(typeof detail === 'string' ? detail : '음성 세션 연결에 실패했습니다.')
      }

      this.agentToken = response.headers.get('X-Jarvis-Agent-Session')
      this.agentMode = response.headers.get('X-Jarvis-Agent-Mode') === 'live' ? 'live' : 'mock'
      const sdp = await response.text()
      signal.throwIfAborted()
      await this.peer.setRemoteDescription({ type: 'answer', sdp })
      await this.waitForChannel()
      this.connected = true
      if (!this.agentToken) this.restoreVoiceDefaults()
      if (this.replaySource) {
        this.replaySource.onended = () => {
          if (signal.aborted) return
          void sender.replaceTrack(track)
            .then(() => this.replayTrack?.stop())
            .catch(() => {
              if (!signal.aborted) this.callbacks.microphoneLost()
            })
        }
        this.replaySource.start()
      }
    } finally {
      clearTimeout(timeout)
    }
  }

  get agentConnected() {
    return this.agentToken !== null
  }

  async notify(eventId: string): Promise<boolean> {
    if (!this.agentToken) return false
    const url = '/api/realtime/session/' + encodeURIComponent(this.agentToken) + '/notify?event_id=' + encodeURIComponent(eventId)
    const response = await fetch(url, { method: 'POST', signal: this.controller.signal })
    return response.status === 202
  }

  private async checkAgent(token: string) {
    try {
      const state = await fetch('/api/realtime/session/' + encodeURIComponent(token), { cache: 'no-store' })
      if (state.status !== 404 || token !== this.agentToken || this.channel.readyState !== 'open') return
      this.agentToken = null
      this.callbacks.agentLost()
      this.restoreVoiceDefaults()
      this.channel.send(JSON.stringify({ type: 'response.create' }))
    } catch {
      // 음성 연결 자체의 장애는 WebRTC 연결 이벤트에서 처리합니다.
    }
  }

  private restoreVoiceDefaults() {
    this.channel.send(JSON.stringify({
      type: 'session.update',
      session: {
        type: 'realtime', tools: [],
        audio: { input: { turn_detection: { type: 'server_vad', create_response: true, interrupt_response: true } } },
      },
    }))
  }

  private prepareWakeAudio(encoded: string): MediaStream {
    const context = this.context
    if (!context) throw new Error('호출어와 함께 받은 음성을 열 수 없습니다.')

    const pcm = atob(encoded)
    const buffer = context.createBuffer(1, pcm.length / 2, 16000)
    const samples = buffer.getChannelData(0)
    for (let i = 0; i < samples.length; i++) {
      const value = pcm.charCodeAt(i * 2) | (pcm.charCodeAt(i * 2 + 1) << 8)
      samples[i] = (value >= 32768 ? value - 65536 : value) / 32768
    }
    const destination = context.createMediaStreamDestination()
    destination.channelCount = 1
    const source = context.createBufferSource()
    source.buffer = buffer
    source.connect(destination)
    this.replaySource = source
    this.replayTrack = destination.stream.getAudioTracks()[0]
    return destination.stream
  }

  private async waitForChannel() {
    const signal = this.controller.signal
    if (this.channel.readyState === 'open') return
    signal.throwIfAborted()
    await new Promise<void>((resolve, reject) => {
      const abort = () => {
        this.channel.removeEventListener('open', open)
        reject(signal.reason)
      }
      const open = () => {
        signal.removeEventListener('abort', abort)
        resolve()
      }
      signal.addEventListener('abort', abort, { once: true })
      this.channel.addEventListener('open', open, { once: true })
    })
  }

  private analyse(stream: MediaStream) {
    const context = this.context
    if (!context) return null
    try {
      const analyser = context.createAnalyser()
      analyser.fftSize = this.samples.length
      const silent = context.createGain()
      silent.gain.value = 0
      context.createMediaStreamSource(stream).connect(analyser).connect(silent).connect(context.destination)
      return analyser
    } catch {
      return null
    }
  }

  level(output: boolean): number {
    const analyser = output ? this.outputAnalyser : this.inputAnalyser
    if (!analyser || this.context?.state !== 'running') return 0
    analyser.getByteTimeDomainData(this.samples)
    let squares = 0
    for (const sample of this.samples) squares += ((sample - 128) / 128) ** 2
    return Math.min(1, Math.sqrt(squares / this.samples.length) * 5)
  }

  spectrum(output: boolean, bins: Uint8Array<ArrayBuffer>): boolean {
    const analyser = output ? this.outputAnalyser : this.inputAnalyser
    if (!analyser || this.context?.state !== 'running') return false
    analyser.getByteFrequencyData(bins)
    return true
  }

  setMuted(muted: boolean) {
    const tracks = this.microphone?.getAudioTracks() ?? []
    tracks.forEach((track) => { track.enabled = !muted })
    if (this.replayTrack) this.replayTrack.enabled = !muted
    this.callbacks.microphoneChanged(!muted && tracks.some((track) => track.readyState === 'live'), tracks[0]?.getSettings())
  }

  greetAfterWake() {
    this.channel.send(JSON.stringify({
      type: 'response.create',
      response: { instructions: '사용자가 호출어로 당신을 불렀습니다. 한국어로 "네, 말씀하세요."라고만 짧게 답하세요.' },
    }))
  }

  say(text: string): boolean {
    if (!this.connected || this.channel.readyState !== 'open') return false
    this.channel.send(JSON.stringify({
      type: 'response.create',
      response: { instructions: 'Read this Korean announcement verbatim:\n' + text, input: [], tool_choice: 'none' },
    }))
    return true
  }

  async play() {
    void this.context?.resume().catch(() => undefined)
    try {
      await this.audio.play()
      this.callbacks.playbackBlocked(false)
    } catch {
      this.callbacks.playbackBlocked(true)
    }
  }

  close() {
    this.connected = false
    this.controller.abort()
    if (this.agentToken) {
      void fetch('/api/realtime/session/' + encodeURIComponent(this.agentToken), {
        method: 'DELETE', keepalive: true,
      }).catch(() => undefined)
      this.agentToken = null
    }
    clearTimeout(this.disconnectTimer)
    this.peer.ontrack = null
    this.peer.onconnectionstatechange = null
    this.channel.onmessage = null
    this.channel.onclose = null
    this.channel.close()
    this.peer.close()
    if (this.replaySource) this.replaySource.onended = null
    this.replayTrack?.stop()
    this.microphone?.getTracks().forEach((track) => {
      track.onended = null
      track.stop()
    })
    this.audio.pause()
    this.audio.srcObject = null
    void this.context?.close().catch(() => undefined)
  }
}
