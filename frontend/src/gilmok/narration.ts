import type { Candidate, Snapshot, VehicleSnapshot, Visit } from './api.ts'

// 화면에서 달라진 내용을 음성 안내 문장으로 바꿉니다. 직전에 말한 상태를 Marks로 기억합니다.
export type Marks = {
  round: string
  scene: string
  delay: number
  comparison: string
  offer: { id: string; item: string; name: string } | null
  visit: { id: string; version: number; arrived: boolean; departed: boolean } | null
  video: string
  sceneShot: string
  notices: Set<string> | null
}

const intros: Record<VehicleSnapshot['scene'], string> = {
  save: '영상에서 찜하기 장면이에요. 영상 링크로 장소를 찾거나 가족 폰에서 빵집을 찜해 보세요.',
  outbound: '가는 길이에요.',
  return: '귀갓길이에요.',
  visit: '',
  extend: '체류 변경 장면이에요. 10분 연장을 미리 보고 운전자 카드에서 확정해 보세요.',
}

export function clock(value: number) {
  const minute = ((value % 1440) + 1440) % 1440
  return `${Math.floor(minute / 60)}시` + (minute % 60 ? ` ${minute % 60}분` : '')
}

function range([first, last]: [number, number]) {
  return first === last ? clock(first) : `${clock(first)}에서 ${clock(last)} 사이`
}

// 서버가 만든 회신 문구의 "17:30", "17:18~17:25"를 소리 내어 읽기 좋은 표현으로 바꿉니다.
export function spoken(text: string) {
  const at = (hour: string, minute: string) => clock(Number(hour) * 60 + Number(minute))
  return text
    .replace(/(\d{1,2}):([0-5]\d)\s*[~–-]\s*(\d{1,2}):([0-5]\d)/g, (_, h1, m1, h2, m2) => `${at(h1, m1)}에서 ${at(h2, m2)} 사이`)
    .replace(/(\d{1,2}):([0-5]\d)/g, (_, hour, minute) => at(hour, minute))
    .replace(/\s+/g, ' ')
    .trim()
}

function sentence(text: string) {
  return /[.?!]$/.test(text) ? text : text + '.'
}

// 시각 표현 뒤에 붙는 서술어. "17시예요", "32분이에요"
function is(text: string) {
  return text + (text.endsWith('분') ? '이에요' : '예요')
}

function comparisonKey(rows: Candidate[]) {
  return rows.map((row) => `${row.item_id}:${row.verdict}:${row.eta?.join('-') ?? ''}`).join('|')
}

/** 추천, 선택 가능, 우회 시간을 아는 곳, 비교하지 못한 곳 순서입니다. 같은 순위는 받은 순서를 지킵니다. */
export function rankCandidates(rows: Candidate[]) {
  const rank = (row: Candidate) => row.verdict === 'chosen' ? 0 : row.verdict === 'eligible' ? 1 : row.detour_min != null ? 2 : 3
  return [...rows].sort((a, b) => rank(a) - rank(b))
}

function comparisonLine(rows: Candidate[]) {
  const shown = rankCandidates(rows).slice(0, 3)
  const parts = shown.map((row) => {
    if (row.verdict === 'chosen' || row.verdict === 'eligible') {
      return `${row.name}, ${row.verdict === 'chosen' ? '추천' : '선택 가능'}${row.eta ? `, 도착 예상 ${range(row.eta)}` : ''}.`
    }
    return `${row.name}, 보류. ${sentence(row.reason)}`
  })
  const held = rows.length > 1 && rows.every((row) => row.verdict !== 'chosen' && row.verdict !== 'eligible')
  return `후보 ${rows.length}곳을 비교했어요. ${parts.join(' ')}${held ? ' 모든 후보를 보류했어요.' : ''}`
}

function dwellText(visit: Visit) {
  return visit.dwell.min === visit.dwell.max ? `${visit.dwell.min}분` : `${visit.dwell.min}분에서 ${visit.dwell.max}분`
}

function homeText(visit: Visit) {
  return `예상 귀가는 ${is(visit.eta == null ? range(visit.eta_range) : clock(visit.eta))}.` +
    (visit.promise_note ? ' ' + visit.promise_note : '')
}

function visitLine(visit: Visit, before: Marks['visit']) {
  const known = before?.id === visit.id ? before : null
  if (!known && visit.arrived_at == null) return `${visit.name} 경유를 승인했어요. 모의 내비에 경유지를 전달했어요.`
  if (visit.departed_at != null && !known?.departed) return `${visit.name}에서 출발했어요. ${homeText(visit)}`
  if (visit.arrived_at != null && !known?.arrived) return `${visit.name}에 도착했어요. 체류 계획은 ${dwellText(visit)}, ${homeText(visit)}`
  return `체류 계획은 ${dwellText(visit)}, ${homeText(visit)}`
}

function videoKey(state: Snapshot) {
  const analysis = state.video_analysis
  return analysis ? `${analysis.id}:${analysis.status}` : ''
}

function videoLine(state: Snapshot) {
  const analysis = state.video_analysis
  if (!analysis || analysis.status === 'processing') return null
  if (analysis.status !== 'ready') return analysis.message || '영상에서 장소를 찾지 못했어요.'
  const names = analysis.candidates.slice(0, 3).map((place) => place.name).join(', ')
  return `영상에서 장소 ${analysis.candidates.length}곳을 찾았어요. ${names}. 찜할 곳을 골라 저장해 보세요.`
}

function sceneKey(state: Snapshot) {
  const analysis = state.scene_analysis
  return analysis ? `${analysis.id}:${analysis.status}` : ''
}

// "성심당으로", "세미원으로", "두물머리로", "서울로"
function toward(name: string) {
  const code = name.charCodeAt(name.length - 1) - 0xac00
  const final = code >= 0 && code < 11172 ? code % 28 : 0
  return name + (final && final !== 8 ? '으로' : '로')
}

/** 현재 장면 분석 결과. 확인된 장소와 추정 후보를 다르게 말합니다. */
function sceneLine(state: Snapshot) {
  const analysis = state.scene_analysis
  if (!analysis || analysis.status === 'processing') return null
  if (analysis.status !== 'ready' || analysis.verification_status === 'unknown') {
    return analysis.message || '이 장면만으로는 장소를 확인하지 못했어요.'
  }
  const [place] = analysis.candidates
  if (analysis.verification_status === 'verified') {
    return `이 장면은 ${toward(place.name)} 확인됐어요.${place.address ? ` 주소는 ${place.address}.` : ''} 찜하려면 화면에서 저장해 주세요.`
  }
  if (analysis.verification_status === 'ambiguous') {
    const names = analysis.candidates.slice(0, 3).map((row) => row.name).join(', ')
    return `이 장면의 후보가 ${analysis.candidates.length}곳이라 하나로 확정하지 않았어요. ${names}. 화면에서 근거를 확인해 주세요.`
  }
  if (place.source === 'visual_inference') {
    const where = place.geo_level === 'region' ? `${place.name} 어딘가` : place.name
    return `자막이나 간판은 없지만, 풍경으로 보면 ${where}${place.geo_level === 'region' ? '' : ' 근처'} 같아요. 추정이니 화면의 근거를 확인해 주세요.`
  }
  if (analysis.analysis_mode === 'timeline') {
    return `영상 흐름으로 보면 지금은 ${place.name} 쪽이에요. 아직 확인된 장소는 아니에요.`
  }
  return `이 장면은 ${toward(place.name)} 보여요. 다만 아직 확인된 장소는 아니에요.`
}

function mark(state: VehicleSnapshot, notices: Snapshot['notices'] | null): Marks {
  const { proposal, visit } = state
  return {
    round: state.round_id, scene: state.scene, delay: state.delay,
    comparison: visit ? '' : comparisonKey(state.comparison),
    offer: proposal ? { id: proposal.id, item: proposal.item_id, name: proposal.candidate.name } : null,
    visit: visit ? { id: visit.id, version: visit.version, arrived: visit.arrived_at != null, departed: visit.departed_at != null } : null,
    video: videoKey(state), sceneShot: sceneKey(state),
    notices: notices ? new Set(notices.map((notice) => notice.id)) : null,
  }
}

/**
 * 직전 상태와 비교해 새로 말할 문장을 만듭니다.
 * `intro`는 화면을 처음 받았을 때 현재 장면을 소개할지 정합니다. 그때 이미 있던 내용은 다시 읽지 않습니다.
 */
export function narrate(before: Marks | null, state: VehicleSnapshot, notices: Snapshot['notices'] | null, intro = true) {
  const marks = mark(state, notices)
  if (!before || before.round !== marks.round) {
    return { marks, lines: intro && intros[state.scene] ? [intros[state.scene]] : [], restart: Boolean(before) }
  }

  const lines: string[] = []
  const { proposal, visit } = state
  if (before.scene !== marks.scene) {
    if (intros[state.scene]) lines.push(intros[state.scene])
    if (state.scene === 'return' && state.promise) {
      lines.push(`직행하면 ${clock(state.direct_eta)}에 도착하고, 가족 귀가 약속은 ${is(clock(state.promise.minute))}.`)
    }
  }
  if (before.delay !== marks.delay) {
    lines.push(`${marks.delay ? `교통 지연 ${marks.delay}분을 반영했어요.` : '교통 지연을 해제했어요.'} 직행 예상 귀가는 ${is(clock(state.direct_eta))}.`)
  }
  if (marks.video !== before.video) {
    const line = videoLine(state)
    if (line) lines.push(line)
  }
  if (marks.sceneShot !== before.sceneShot) {
    const line = sceneLine(state)
    if (line) lines.push(line)
  }

  const offered = proposal && before.offer?.id !== proposal.id
  // 후보가 하나뿐이고 바로 제안이 열리면 제안 문장만으로 충분합니다.
  if (marks.comparison && marks.comparison !== before.comparison && !(offered && state.comparison.length === 1)) {
    lines.push(comparisonLine(state.comparison))
  }
  if (before.offer && !proposal && state.items.find((item) => item.id === before.offer?.item)?.status === 'declined') {
    lines.push(`${before.offer.name} 경유를 거절했어요.`)
  }
  if (offered) lines.push((proposal.selected ? '조수석이 선택했어요. ' : '') + offerLine(proposal.candidate))
  if (visit && (before.visit?.id !== visit.id || before.visit.version !== visit.version)) {
    lines.push(visitLine(visit, before.visit))
  }
  if (notices && before.notices) {
    for (const notice of notices) {
      if (!before.notices.has(notice.id)) lines.push(`가족에게 회신했어요. ${notice.message}`)
    }
  }
  if (!notices) marks.notices = before.notices
  return { marks, lines: lines.map(spoken), restart: false }
}

export function offerLine(candidate: Candidate) {
  return spoken(`${candidate.name}에 들르면 ${candidate.detour_min ?? 0}분 더 걸려요. 들를까요?`)
}
