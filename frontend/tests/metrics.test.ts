import assert from 'node:assert/strict'
import { test } from 'node:test'
import { addUsage, emptyUsage, estimateUsd, latencySummary } from '../src/voice/metrics.ts'

test('aggregates latency using nearest rank percentiles', () => {
  assert.deepEqual(latencySummary([100, 300, 200, 500, 400]), { count: 5, average: 300, p50: 300, p95: 500 })
  assert.equal(latencySummary([]), null)
})

test('estimates cached and uncached modality costs separately', () => {
  const counted = addUsage(emptyUsage, {
    input_tokens: 140, output_tokens: 30,
    input_token_details: { text_tokens: 90, audio_tokens: 50, cached_tokens: 50,
      cached_tokens_details: { text_tokens: 40, audio_tokens: 10 } },
    output_token_details: { text_tokens: 10, audio_tokens: 20 },
  })
  assert.equal(counted.input, 140)
  assert.equal(counted.output, 30)
  assert.ok(Math.abs((estimateUsd(counted, 'gpt-realtime-2.1-mini') ?? 0) - 0.0008594) < 0.00000001)
  assert.equal(estimateUsd(counted, 'unknown'), null)
  assert.equal(estimateUsd(addUsage(emptyUsage, { input_tokens: 10 }), 'gpt-realtime-2.1-mini'), null)
})
