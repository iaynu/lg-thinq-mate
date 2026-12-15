export type Phase = 'idle' | 'connecting' | 'reconnecting' | 'ready' | 'listening' | 'processing' | 'speaking' | 'error'
export type Transcript = { id: string; role: 'user' | 'assistant'; text: string; final: boolean }
export type VoiceLog = { id: number; time: string; text: string; level: 'info' | 'error' }
export type RealtimeEvent = {
  type: string
  item_id?: string
  response_id?: string
  delta?: string
  transcript?: string
  response?: { id?: string; status?: string; usage?: ProviderUsage }
  item?: { type?: string; name?: string; call_id?: string; output?: string }
}

export type VoiceState = {
  phase: Phase
  transcripts: Transcript[]
  logs: VoiceLog[]
  latencyMs: number | null
  latencySamples: number[]
  usage: SessionUsage
  countedResponses: string[]
  speechStoppedAt: number | null
  responseId: string | null
  audioResponseId: string | null
  previousAudioId: string | null
  notice: string | null
}

export const initialVoiceState: VoiceState = {
  phase: 'idle',
  transcripts: [],
  logs: [],
  latencyMs: null,
  latencySamples: [],
  usage: emptyUsage,
  countedResponses: [],
  speechStoppedAt: null,
  responseId: null,
  audioResponseId: null,
  previousAudioId: null,
  notice: null,
}

type Action =
  | { type: 'start' }
  | { type: 'phase'; phase: Phase; notice?: string }
  | { type: 'log'; log: VoiceLog }
  | { type: 'server'; event: RealtimeEvent; now: number }

function transcript(state: VoiceState, id: string | undefined, role: Transcript['role'], text = '', final = false): VoiceState {
  if (!id) return state
  const current = state.transcripts.find((line) => line.id === id)
  if (current?.final) return state

  const line = { id, role, text: final ? text || current?.text || '' : (current?.text ?? '') + text, final }
  return {
    ...state,
    transcripts: current
      ? state.transcripts.map((other) => other.id === id ? line : other)
      : [...state.transcripts, line].slice(-100),
  }
}

export function readRealtimeEvent(data: unknown): RealtimeEvent | null {
  if (typeof data !== 'string') return null
  try {
    const event = JSON.parse(data)
    return event && typeof event.type === 'string' ? event : null
  } catch {
    return null
  }
}

export function voiceReducer(state: VoiceState, action: Action): VoiceState {
  if (action.type === 'start') return { ...initialVoiceState, phase: 'connecting' }
  if (action.type === 'log') return { ...state, logs: [...state.logs, action.log].slice(-60) }
  if (action.type === 'phase') {
    if (action.phase === 'reconnecting' || action.phase === 'idle' || action.phase === 'error') {
      return {
        ...state,
        phase: action.phase,
        notice: action.notice ?? null,
        speechStoppedAt: null,
        responseId: null,
        audioResponseId: null,
        previousAudioId: null,
      }
    }
    if (action.phase === 'ready' && ['listening', 'processing', 'speaking'].includes(state.phase)) return state
    return { ...state, phase: action.phase, notice: action.notice ?? null }
  }

  const event = action.event
  switch (event.type) {
    case 'input_audio_buffer.speech_started':
      return {
        ...state,
        phase: 'listening',
        speechStoppedAt: null,
        previousAudioId: state.responseId ?? state.audioResponseId ?? state.previousAudioId,
        audioResponseId: null,
        responseId: null,
      }
    case 'input_audio_buffer.speech_stopped':
      return transcript({ ...state, phase: 'processing', speechStoppedAt: action.now }, event.item_id, 'user')
    case 'conversation.item.input_audio_transcription.delta':
      return transcript(state, event.item_id, 'user', event.delta)
    case 'conversation.item.input_audio_transcription.completed':
      return transcript(state, event.item_id, 'user', event.transcript || '발화를 인식하지 못했습니다.', true)
    case 'conversation.item.input_audio_transcription.failed':
      return transcript(state, event.item_id, 'user', '자막을 생성할 수 없습니다.', true)
    case 'response.created':
      return state.phase === 'listening'
        ? state
        : { ...state, phase: 'processing', responseId: event.response?.id ?? null }
    case 'response.output_audio_transcript.delta':
      return transcript(state, event.item_id, 'assistant', event.delta)
    case 'response.output_audio_transcript.done':
      return transcript(state, event.item_id, 'assistant', event.transcript, true)
    case 'output_audio_buffer.started': {
      const responseId = event.response_id ?? null
      if (state.phase === 'listening' ||
        (responseId && (responseId === state.previousAudioId ||
          (state.responseId && responseId !== state.responseId)))) return state

      const latency = state.speechStoppedAt === null ? null : Math.round(action.now - state.speechStoppedAt)
      return {
        ...state,
        phase: 'speaking',
        audioResponseId: responseId,
        latencyMs: latency ?? state.latencyMs,
        latencySamples: latency === null ? state.latencySamples : [...state.latencySamples, latency].slice(-100),
        speechStoppedAt: null,
      }
    }
    case 'output_audio_buffer.stopped':
    case 'output_audio_buffer.cleared':
      return state.audioResponseId && event.response_id === state.audioResponseId
        ? { ...state, phase: 'ready', audioResponseId: null, responseId: null }
        : state
    case 'response.done': {
      const response = event.response
      if (response?.id && response.usage && !state.countedResponses.includes(response.id)) {
        state = {
          ...state, usage: addUsage(state.usage, response.usage),
          countedResponses: [...state.countedResponses, response.id],
        }
      }
      return event.response?.status !== 'completed' && state.phase === 'processing' &&
        Boolean(event.response?.id) && event.response?.id === state.responseId
        ? { ...state, phase: 'ready', speechStoppedAt: null, responseId: null }
        : state
    }
    default:
      return state
  }
}
import { addUsage, emptyUsage, type ProviderUsage, type SessionUsage } from './metrics.ts'

