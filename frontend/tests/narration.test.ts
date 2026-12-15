import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Candidate, VehicleSnapshot, Visit } from '../src/gilmok/api.ts'
import { clock, narrate, rankCandidates, spoken } from '../src/gilmok/narration.ts'

const mart: Candidate = { item_id: 'errand', name: '두물머리 마트', category: '마트', detour_min: 4,
  dwell: { min: 8, max: 15, source: 'category_default' }, eta: [1038, 1045], verdict: 'chosen', reason: '귀가 여유와 우회 한도 충족' }
const cafe: Candidate = { item_id: 'cafe', name: '젤라또 카페', category: '카페', detour_min: 9,
  dwell: { min: 5, max: 12, source: 'category_default' }, eta: [1040, 1047], verdict: 'margin_short', reason: '귀가 여유 5분을 확보하기 어려워요' }

function vehicle(changes: Partial<VehicleSnapshot> = {}): VehicleSnapshot {
  return {
    round_id: 'round', seq: 1, role: 'presenter', items: [], notices: [], video_analysis: null,
    scene: 'return', clock: { day: 1, minute: 993, running: false, speed: 30 }, stopped: true,
    promise: { minute: 1050 }, margin_min: 5, direct_eta: 1026, delay: 0, comparison: [], proposal: null, visit: null,
    ...changes,
  }
}

function visit(changes: Partial<Visit> = {}): Visit {
  return {
    id: 'visit', version: 1, item_id: 'errand', name: '두물머리 마트', scene: 'return',
    dwell: { min: 8, max: 15, source: 'category_default' }, eta_range: [1038, 1045],
    arrived_at: null, planned_departure: null, departed_at: null, eta: null, departure_unconfirmed: false, promise_note: null,
    ...changes,
  }
}

test('reads clock times the way they are spoken', () => {
  assert.equal(clock(1050), '17시 30분')
  assert.equal(clock(1020), '17시')
  assert.equal(spoken('예상 귀가 17:18~17:25. 약속한 17:30보다 2분 늦어요.'),
    '예상 귀가 17시 18분에서 17시 25분 사이. 약속한 17시 30분보다 2분 늦어요.')
})

test('introduces the first screen only and stays quiet about what was already there', () => {
  const state = vehicle({ comparison: [mart, cafe] })
  const first = narrate(null, state, [{ id: 'old', item_id: 'errand', message: '이전 회신', minute: 990 }])
  assert.deepEqual(first.lines, ['귀갓길이에요.'])
  assert.deepEqual(narrate(first.marks, state, [{ id: 'old', item_id: 'errand', message: '이전 회신', minute: 990 }]).lines, [])
  assert.deepEqual(narrate(null, state, null, false).lines, [])
})

test('speaks the comparison and then the offer when the driver has to answer', () => {
  const before = narrate(null, vehicle(), []).marks
  const proposal = { id: 'offer', version: 1, item_id: 'errand', candidate: mart, selected: false }
  const { lines, marks } = narrate(before, vehicle({ comparison: [mart, cafe], proposal }), [])
  assert.deepEqual(lines, [
    '후보 2곳을 비교했어요. 두물머리 마트, 추천, 도착 예상 17시 18분에서 17시 25분 사이. 젤라또 카페, 보류. 귀가 여유 5분을 확보하기 어려워요.',
    '두물머리 마트에 들르면 4분 더 걸려요. 들를까요?',
  ])
  assert.deepEqual(narrate(marks, vehicle({ comparison: [mart, cafe], proposal }), []).lines, [])
})

test('skips the comparison when the only candidate is offered straight away', () => {
  const before = narrate(null, vehicle({ scene: 'outbound' }), []).marks
  const bakery = { ...mart, item_id: 'bakery', name: '양평 빵집', detour_min: 6 }
  const proposal = { id: 'offer', version: 1, item_id: 'bakery', candidate: bakery, selected: true }
  assert.deepEqual(narrate(before, vehicle({ scene: 'outbound', comparison: [bakery], proposal }), []).lines,
    ['조수석이 선택했어요. 양평 빵집에 들르면 6분 더 걸려요. 들를까요?'])
})

test('follows a visit from approval to arrival and a confirmed dwell change', () => {
  const proposal = { id: 'offer', version: 1, item_id: 'errand', candidate: mart, selected: false }
  let step = narrate(narrate(null, vehicle(), []).marks, vehicle({ comparison: [mart], proposal }), [])
  step = narrate(step.marks, vehicle({ visit: visit() }),
    [{ id: 'reply', item_id: 'errand', message: '두부·대파 부탁을 경로에 반영했어요. 예상 귀가 17:18~17:25.', minute: 993 }])
  assert.deepEqual(step.lines, [
    '두물머리 마트 경유를 승인했어요. 모의 내비에 경유지를 전달했어요.',
    '가족에게 회신했어요. 두부·대파 부탁을 경로에 반영했어요. 예상 귀가 17시 18분에서 17시 25분 사이.',
  ])

  const arrived = visit({ version: 2, arrived_at: 1000, planned_departure: 1012, eta: 1042,
    dwell: { min: 12, max: 12, source: 'visit_override' }, promise_note: '귀가 약속까지 8분 남아요.' })
  step = narrate(step.marks, vehicle({ scene: 'visit', visit: arrived }), null)
  assert.deepEqual(step.lines, ['두물머리 마트에 도착했어요. 체류 계획은 12분, 예상 귀가는 17시 22분이에요. 귀가 약속까지 8분 남아요.'])

  const extended = { ...arrived, version: 3, eta: 1052, dwell: { min: 22, max: 22, source: 'visit_override' },
    promise_note: '약속한 17:30보다 2분 늦어요.' }
  step = narrate(step.marks, vehicle({ scene: 'visit', visit: extended }), null)
  assert.deepEqual(step.lines, ['체류 계획은 22분, 예상 귀가는 17시 32분이에요. 약속한 17시 30분보다 2분 늦어요.'])
})

test('announces a declined offer, a traffic delay and a new round', () => {
  const proposal = { id: 'offer', version: 1, item_id: 'errand', candidate: mart, selected: false }
  let step = narrate(narrate(null, vehicle(), []).marks, vehicle({ comparison: [mart], proposal }), [])
  const declined = { id: 'errand', kind: 'errand' as const, title: '두부·대파', status: 'declined' }
  step = narrate(step.marks, vehicle({ items: [declined] }), [])
  assert.deepEqual(step.lines, ['두물머리 마트 경유를 거절했어요.'])

  step = narrate(step.marks, vehicle({ items: [declined], delay: 5, direct_eta: 1031 }), [])
  assert.deepEqual(step.lines, ['교통 지연 5분을 반영했어요. 직행 예상 귀가는 17시 11분이에요.'])

  const restarted = narrate(step.marks, vehicle({ round_id: 'next', scene: 'save' }), [])
  assert.equal(restarted.restart, true)
  assert.equal(restarted.lines.length, 1)
})

test('lists comparable places before the ones without a measured detour', () => {
  const held: Candidate = { item_id: 'far', name: '먼 빵집', verdict: 'unavailable', reason: '멀리 있어요' }
  const garden: Candidate = { item_id: 'garden', name: '세미원', detour_min: 4, detour_source: 'kakao', verdict: 'dwell_needed', reason: '머물 시간을 정해 주세요' }
  assert.deepEqual(rankCandidates([held, garden, cafe, mart]).map((row) => row.item_id), ['errand', 'garden', 'cafe', 'far'])
})
