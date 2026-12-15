import assert from 'node:assert/strict'
import test from 'node:test'
import { expectedTime, isPlaceQuestion, parseVideoId, stopIndexAt, playerState, shouldReport, stamp, startSeconds, type Reading } from '../src/gilmok/playback.ts'
import { narrate } from '../src/gilmok/narration.ts'
import { isBlank } from '../src/gilmok/useFrameCapture.ts'
import type { SceneAnalysis, ScenePlace, VehicleSnapshot } from '../src/gilmok/api.ts'

const playing: Reading = {
  video_id: 'O-pHcoyYUcM', title: '대전 여행', current_time_sec: 60, duration_sec: 900, player_state: 'playing', playback_rate: 1,
}

test('공개 YouTube HTTPS 링크에서만 영상 ID를 꺼낸다', () => {
  assert.equal(parseVideoId('https://youtu.be/O-pHcoyYUcM?t=90'), 'O-pHcoyYUcM')
  assert.equal(parseVideoId(' https://www.youtube.com/watch?v=O-pHcoyYUcM&list=PL1 '), 'O-pHcoyYUcM')
  assert.equal(parseVideoId('https://m.youtube.com/shorts/O-pHcoyYUcM'), 'O-pHcoyYUcM')
  assert.equal(parseVideoId('https://www.youtube.com/live/O-pHcoyYUcM'), 'O-pHcoyYUcM')
  for (const rejected of ['http://youtu.be/O-pHcoyYUcM', 'https://youtu.be/short', 'https://evil.example/watch?v=O-pHcoyYUcM',
    'https://user@youtu.be/O-pHcoyYUcM', 'https://youtu.be:8443/O-pHcoyYUcM', 'https://www.youtube.com/embed/O-pHcoyYUcM',
    'javascript:alert(1)', 'O-pHcoyYUcM', '']) {
    assert.equal(parseVideoId(rejected), null, rejected)
  }
})

test('링크의 시작 시각과 재생 시각 표기를 읽는다', () => {
  assert.equal(startSeconds('https://youtu.be/O-pHcoyYUcM?t=90'), 90)
  assert.equal(startSeconds('https://youtu.be/O-pHcoyYUcM?t=90s'), 90)
  assert.equal(startSeconds('https://www.youtube.com/watch?v=O-pHcoyYUcM&t=1h2m5s'), 3725)
  assert.equal(startSeconds('https://www.youtube.com/watch?v=O-pHcoyYUcM&start=45'), 45)
  assert.equal(startSeconds('https://youtu.be/O-pHcoyYUcM?t=soon'), 0)
  assert.equal(startSeconds('https://youtu.be/O-pHcoyYUcM'), 0)
  assert.equal(stamp(185.9), '3:05')
  assert.equal(stamp(3725), '1:02:05')
  assert.equal(stamp(-3), '0:00')
  assert.deepEqual([-1, 0, 1, 2, 3, 5, 99].map(playerState), ['unstarted', 'ended', 'playing', 'paused', 'buffering', 'cued', 'unstarted'])
})

test('재생 위치는 변화가 있을 때와 재생 중 5초마다만 서버에 알린다', () => {
  assert.equal(shouldReport(null, playing, 0), true)
  // 그대로 재생 중이면 5초가 되기 전에는 다시 보내지 않는다.
  assert.equal(shouldReport(playing, { ...playing, current_time_sec: 62 }, 2000), false)
  assert.equal(shouldReport(playing, { ...playing, current_time_sec: 65 }, 5000), true)
  // 사용자가 다른 장면으로 건너뛰면 바로 알린다.
  assert.equal(shouldReport(playing, { ...playing, current_time_sec: 300 }, 1000), true)
  assert.equal(shouldReport(playing, { ...playing, current_time_sec: 30 }, 1000), true)
  assert.equal(shouldReport(playing, { ...playing, player_state: 'paused', current_time_sec: 61 }, 1000), true)
  assert.equal(shouldReport(playing, { ...playing, video_id: 'JejuAbc123_' }, 1000), true)
  assert.equal(shouldReport(playing, { ...playing, playback_rate: 2, current_time_sec: 61 }, 1000), true)
  // 일시정지한 채 오래 두어도 다시 보내지 않는다.
  const paused: Reading = { ...playing, player_state: 'paused' }
  assert.equal(shouldReport(paused, paused, 60_000), false)
  assert.equal(expectedTime({ ...playing, playback_rate: 2 }, 3000), 66)
  assert.equal(expectedTime(paused, 3000), 60)
})

const place = {
  id: 'p1', name: '성심당 본점', area: '대전 중구', region: '대전 중구', category: '베이커리', address: '대전 중구 대종로480번길 15',
  address_source: 'https://place.map.kakao.com/1', address_source_title: '카카오맵', evidence: '성심당 본점', source: 'scene',
  evidence_url: 'https://www.youtube.com/watch?v=O-pHcoyYUcM&t=120s', map_url: 'https://www.google.com/maps/search/?api=1&query=x',
  place_id: '1', latitude: 36.3, longitude: 127.4, presence: 'shown', evidence_level: 'strong', confidence_level: 'high',
  verification_status: 'verified', map_match: 'matched', evidence_items: [], reasoning: '',
} satisfies ScenePlace

function scene(overrides: Partial<SceneAnalysis>): SceneAnalysis {
  return {
    id: 'a1', analysis_mode: 'current_scene', video_id: 'O-pHcoyYUcM', url: 'https://www.youtube.com/watch?v=O-pHcoyYUcM', title: '대전 여행',
    target_timestamp_sec: 125, question: '여기 어디야?', status: 'ready', verification_status: 'verified', candidates: [place], ...overrides,
  }
}

function state(analysis: SceneAnalysis | null): VehicleSnapshot {
  return {
    round_id: 'r1', seq: 1, role: 'presenter', items: [], notices: [], video_analysis: null, scene_analysis: analysis,
    scene: 'save', clock: { day: 0, minute: 1290, running: false, speed: 30 }, stopped: true, promise: null, margin_min: 12,
    direct_eta: 652, delay: 0, comparison: [], proposal: null, visit: null,
  }
}

test('현재 장면 분석 결과는 확인된 장소와 추정 후보를 구분해 말한다', () => {
  const start = narrate(null, state(null), [], false).marks
  const waiting = narrate(start, state(scene({ status: 'processing', verification_status: 'unknown', candidates: [] })), [])
  assert.deepEqual(waiting.lines, [])

  const confirmed = narrate(waiting.marks, state(scene({})), [])
  assert.deepEqual(confirmed.lines, ['이 장면은 성심당 본점으로 확인됐어요. 주소는 대전 중구 대종로480번길 15. 찜하려면 화면에서 저장해 주세요.'])
  assert.deepEqual(narrate(confirmed.marks, state(scene({})), []).lines, [])

  const guess = { ...place, name: '두물머리', address: '', verification_status: 'candidate' as const }
  const guessed = narrate(confirmed.marks, state(scene({ id: 'a2', verification_status: 'candidate', candidates: [guess] })), [])
  assert.deepEqual(guessed.lines, ['이 장면은 두물머리로 보여요. 다만 아직 확인된 장소는 아니에요.'])

  const both = narrate(guessed.marks, state(scene({ id: 'a3', verification_status: 'ambiguous', candidates: [place, guess] })), [])
  assert.match(both.lines[0], /후보가 2곳이라 하나로 확정하지 않았어요\. 성심당 본점, 두물머리\./)

  const none = narrate(both.marks, state(scene({ id: 'a4', status: 'no_place', verification_status: 'unknown', candidates: [],
    message: '이 장면만으로는 장소를 확인하지 못했어요.' })), [])
  assert.deepEqual(none.lines, ['이 장면만으로는 장소를 확인하지 못했어요.'])

  const before = narrate(none.marks, state(scene({ id: 'a5', verification_status: 'unknown',
    candidates: [{ ...place, presence: 'earlier', verification_status: 'candidate' }],
    message: '지금 화면의 장소는 확인하지 못했어요. 영상에서 언급되거나 앞 장면에 나온 곳을 참고로 보여 드려요.' })), [])
  assert.deepEqual(before.lines, ['지금 화면의 장소는 확인하지 못했어요. 영상에서 언급되거나 앞 장면에 나온 곳을 참고로 보여 드려요.'])
})

test('지금 화면의 장소를 묻는 말만 장면 질문으로 본다', () => {
  for (const line of ['여기 어디야?', '여기 어디예요', '저기 어딘지 알아?', '이 가게 이름 뭐야?', '방금 나온 곳 어디야', '이 장면 어디야']) {
    assert.equal(isPlaceQuestion(line), true, line)
  }
  for (const line of ['지금 집에 몇 시에 도착해?', '저장한 장소 알려 줘', '고마워', '어디 가고 싶어?', '찜한 곳 어디야?']) {
    assert.equal(isPlaceQuestion(line), false, line)
  }
})

test('검은 화면은 보내지 않는다', () => {
  const pixels = (value: number) => new Uint8ClampedArray([value, value, value, 255, 0, 0, 0, 255])
  assert.equal(isBlank(pixels(0)), true)
  assert.equal(isBlank(pixels(15)), true)
  assert.equal(isBlank(pixels(120)), false)
})

test('동선 목록에서 지금 재생 위치의 장소를 찾는다', () => {
  const stops = [
    { start_sec: 0, end_sec: 100, place: '대전역' },
    { start_sec: 100, end_sec: 300, place: '버스 안' },
    { start_sec: 300, end_sec: 420, place: '' },
  ]
  assert.equal(stopIndexAt(stops, 50), 0)
  assert.equal(stopIndexAt(stops, 100), 1)  // 경계에서는 뒤 장소입니다.
  assert.equal(stopIndexAt(stops, 350), -1)  // 장소가 빈 구간은 강조하지 않습니다.
  assert.equal(stopIndexAt(stops, 999), -1)
})
