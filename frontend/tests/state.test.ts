import assert from 'node:assert/strict'
import { test } from 'node:test'
import { voiceReducer, initialVoiceState, readRealtimeEvent, type RealtimeEvent } from '../src/voice/state.ts'

function server(state: typeof initialVoiceState, event: RealtimeEvent, now = 0) {
  return voiceReducer(state, { type: 'server', event, now })
}

test('keeps the user turn first when their transcription finishes after the response starts', () => {
  let state = server(initialVoiceState, { type: 'input_audio_buffer.speech_stopped', item_id: 'user' }, 100)
  state = server(state, { type: 'response.created', response: { id: 'response' } })
  state = server(state, { type: 'response.output_audio_transcript.delta', item_id: 'assistant', delta: '안녕' })
  state = server(state, { type: 'response.output_audio_transcript.delta', item_id: 'assistant', delta: '하세요.' })
  state = server(state, { type: 'output_audio_buffer.started', response_id: 'response' }, 390)
  assert.equal(state.phase, 'speaking')
  assert.equal(state.latencyMs, 290)
  assert.equal(state.transcripts[1].text, '안녕하세요.')

  state = server(state, { type: 'conversation.item.input_audio_transcription.completed', item_id: 'user', transcript: '자비스, 안녕.' })
  state = server(state, { type: 'response.output_audio_transcript.done', item_id: 'assistant', transcript: '안녕하세요.' })
  assert.deepEqual(state.transcripts.map(({ role, text, final }) => [role, text, final]), [
    ['user', '자비스, 안녕.', true],
    ['assistant', '안녕하세요.', true],
  ])
  state = server(state, { type: 'response.done', response: { id: 'response', status: 'completed' } })
  assert.equal(state.phase, 'speaking')
  state = server(state, { type: 'output_audio_buffer.stopped', response_id: 'response' })
  assert.equal(state.phase, 'ready')
})

test('ignores late playback events from an interrupted response', () => {
  let state = server(initialVoiceState, { type: 'input_audio_buffer.speech_stopped', item_id: 'first' })
  state = server(state, { type: 'response.created', response: { id: 'old' } })
  state = server(state, { type: 'output_audio_buffer.started', response_id: 'old' })
  state = server(state, { type: 'input_audio_buffer.speech_started', item_id: 'second' })
  assert.equal(state.phase, 'listening')
  state = server(state, { type: 'input_audio_buffer.speech_stopped', item_id: 'second' }, 1000)
  state = server(state, { type: 'output_audio_buffer.started', response_id: 'old' }, 1050)
  assert.equal(state.phase, 'processing')
  state = server(state, { type: 'response.created', response: { id: 'new' } })
  state = server(state, { type: 'output_audio_buffer.started', response_id: 'new' }, 1125)
  state = server(state, { type: 'output_audio_buffer.cleared', response_id: 'old' })
  assert.equal(state.phase, 'speaking')
  assert.equal(state.latencyMs, 125)
})

test('manual session start clears conversation state while reconnect keeps displayed captions', () => {
  const state = server(initialVoiceState, { type: 'input_audio_buffer.speech_stopped', item_id: 'old' }, 1)
  const reconnecting = voiceReducer(state, { type: 'phase', phase: 'reconnecting' })
  assert.equal(reconnecting.transcripts.length, 1)
  assert.equal(reconnecting.speechStoppedAt, null)
  assert.deepEqual(voiceReducer(reconnecting, { type: 'start' }).transcripts, [])
})

test('rejects malformed or non-event data channel frames', () => {
  assert.equal(readRealtimeEvent('{broken'), null)
  assert.equal(readRealtimeEvent('null'), null)
  assert.equal(readRealtimeEvent('{}'), null)
  assert.deepEqual(readRealtimeEvent('{"type":"session.created"}'), { type: 'session.created' })
})

