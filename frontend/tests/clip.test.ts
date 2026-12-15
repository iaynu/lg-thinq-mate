import assert from 'node:assert/strict'
import { test } from 'node:test'
import { clipStep, clockSeconds, clockText, editWindow, type ClipPhase, type PlayerState } from '../src/gilmok/playback.ts'

const clip = { start: 68, end: 77 }

function follow(phase: ClipPhase, samples: [number, PlayerState][]) {
  return samples.map(([time, state]) => {
    const next = clipStep(phase, clip, time, state)
    phase = next.phase
    return [next.phase, next.command]
  })
}

test('waits until the new clip really starts before watching its end', () => {
  // 앞 카드의 위치(600초)가 잠깐 남아 있어도 바로 끝난 것으로 보지 않습니다.
  assert.deepEqual(follow('loading', [[600, 'playing'], [0, 'unstarted'], [68, 'buffering'], [68.1, 'playing']]),
    [['loading', null], ['loading', null], ['loading', null], ['running', null]])
})

test('stops at the end of the clip and keeps pausing until the player obeys', () => {
  assert.deepEqual(follow('running', [[76.9, 'playing'], [77.1, 'playing'], [77.2, 'playing'], [77.2, 'paused'], [77.2, 'paused']]),
    [['running', null], ['stopping', 'pause'], ['stopping', 'pause'], ['done', null], ['done', null]])
  assert.deepEqual(follow('running', [[77, 'ended']]), [['done', null]])
})

test('replays from the start when the viewer presses play after the end or seeks before the clip', () => {
  assert.deepEqual(follow('done', [[77.2, 'playing'], [77.2, 'playing'], [68, 'playing']]),
    [['loading', 'replay'], ['loading', null], ['running', null]])
  assert.deepEqual(follow('running', [[12, 'playing']]), [['loading', 'replay']])
})

test('pausing inside the clip does not end it', () => {
  assert.deepEqual(follow('running', [[70, 'paused'], [70, 'playing']]), [['running', null], ['running', null]])
})

test('review times round-trip without changing the stored value', () => {
  for (const value of [0, 5, 59.9, 60, 65.5, 544.5, 3725]) assert.equal(clockSeconds(clockText(value)), value)
  assert.equal(clockText(65.5), '1:05.5')
  assert.equal(clockText(null), '')
  assert.equal(clockSeconds('1:02:05'), 3725)
  for (const value of ['', 'abc', '1:', '-5', '1:2:3:4']) assert.equal(clockSeconds(value), null)
})

test('takes fifteen seconds from the current time without leaving the video', () => {
  assert.deepEqual(editWindow(65.52, 800), { start: 65.5, end: 80.5 })
  assert.deepEqual(editWindow(795, 800.06), { start: 785, end: 800 })
  assert.deepEqual(editWindow(3, 9), { start: 0, end: 9 })
  assert.deepEqual(editWindow(10, null), { start: 10, end: 25 })
})
