import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { ArrowRight, CarFront, Clock3, Link2, MapPin, Mic, RotateCcw, ShoppingBasket, Smartphone, Volume2, VolumeX } from 'lucide-react'
import { call, demoAPI, eta, time, useRoom, type Candidate, type Host, type Role, type Scene, type SceneEditResult,
  type Snapshot, type VehicleSnapshot, type VideoAnalysis, type Visit } from './api'
import { Dock } from '../Dock'
import { narrate, offerLine, rankCandidates, type Marks } from './narration'
import { TravelAssistant } from './TravelAssistant'
import { VideoFinder } from './VideoFinder'
import { VideoPlayer } from './VideoPlayer'
import { isPlaceQuestion, stamp } from './playback'
import { useNarrator } from './useNarrator'
import { usePushToTalk } from './usePushToTalk'
import './gilmok.css'

const scenes: Record<Scene, [string, string]> = {
  save: ['영상에서 찜하기', '영상 링크로 실제 장소를 찾거나 가족 폰에서 시연용 빵집을 찜해 보세요.'],
  outbound: ['가는 길', '정차 중에 찜한 빵집을 선택하고 경유지를 승인해 보세요.'],
  return: ['귀갓길', '가족 부탁을 보내면 카페와 함께 비교해요.'],
  visit: ['경유지 도착', '방문 체류 시간으로 예상 귀가 시각을 계산해요.'],
  extend: ['체류 변경', '10분 연장을 미리 보고 운전자 패널에서 확정해 보세요.'],
}
const sceneOrder = Object.keys(scenes) as Scene[]
const itemStatus: Record<string, string> = { pending: '보관 중', accepted: '경유 예정', cancelled: '취소', declined: '거절' }
type Command = (role: Role, body: object) => Promise<{ preview?: Visit; duplicate?: boolean }>

function readStorage<T>(key: string): T | null {
  try { return JSON.parse(sessionStorage.getItem(key) || 'null') as T | null } catch { return null }
}

function FamilyPhone({ state, connected, guest, action }: {
  state: Snapshot | null; connected: boolean; guest: boolean; action: Command
}) {
  const [request, setRequest] = useState('')
  const [privateShare, setPrivateShare] = useState(guest)
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const draft = useRef<{ text: string; share: string; id: string } | null>(null)
  const role = guest ? 'guest' : 'family'

  async function send(body: object, success: string) {
    setBusy(true)
    setMessage('')
    try {
      const result = await action(role, body)
      setMessage(result.duplicate ? '이미 보관함에 있어요.' : success)
      return true
    } catch (error) {
      setMessage(error instanceof Error ? error.message : '저장할 수 없어요.')
      return false
    } finally {
      setBusy(false)
    }
  }

  async function sendRequest(event: FormEvent) {
    event.preventDefault()
    const text = request.trim()
    const share = privateShare ? 'status_only' : 'eta'
    if (draft.current?.text !== text || draft.current?.share !== share) draft.current = { text, share, id: crypto.randomUUID() }
    if (await send({ kind: 'request', text, share, request_id: draft.current.id }, '부탁을 보관함에 넣었어요.')) {
      draft.current = null
      setRequest('')
    }
  }

  return <section className="g-card g-phone" aria-label={guest ? '평가자 화면' : '가족 화면'}>
    <div className="g-card-title"><Smartphone size={19} /><h2>{guest ? '평가자 체험' : '가족 폰'}</h2><span>{guest ? '게스트' : '우리 가족'}</span></div>
    {!guest && <div className="g-fixture"><button type="button" className="g-quiet" disabled={!connected || busy}
      onClick={() => void send({ kind: 'video', url: 'https://youtu.be/DemoBakery1' }, '시연용 양평 빵집을 저장했어요.')}>시연용 빵집 찜</button></div>}
    <form onSubmit={(event) => void sendRequest(event)}>
      <label htmlFor="g-errand">{guest ? '이번 경로에 남길 부탁' : '할머니의 부탁'}</label>
      <textarea id="g-errand" value={request} onChange={(event) => setRequest(event.target.value)} maxLength={240} required
        placeholder="두부랑 대파 좀 사 와" rows={2} />
      <label className="g-check"><input type="checkbox" checked={privateShare} onChange={(event) => setPrivateShare(event.target.checked)} />회신에 장소 숨기기</label>
      <div className="g-inline"><button className="g-primary" disabled={!connected || busy || !request.trim()}>부탁 보내기</button>
        <button type="button" className="g-quiet" onClick={() => setRequest('두부랑 대파 좀 사 와')}>예문 입력</button></div>
    </form>
    {message && <p className="g-message" role="status">{message}</p>}
    <section className="g-inbox" aria-labelledby="g-replies">
      <h3 id="g-replies">받은 회신</h3>
      {state?.notices.length ? <ul>{[...state.notices].reverse().map((notice) => <li key={notice.id}>
        <time>{time(notice.minute)}</time><p>{notice.message}</p>
      </li>)}</ul> : <p className="g-muted">아직 받은 회신이 없어요.</p>}
    </section>
    <section className="g-inbox" aria-labelledby="g-items">
      <h3 id="g-items">들를 일 보관함</h3>
      {state?.items.length ? <ul>{[...state.items].reverse().map((item) => <li key={item.id}>
        <div className="g-between"><strong>{item.title}</strong><span>{itemStatus[item.status] ?? item.status}</span></div>
        {item.kind === 'errand' && <><p>{item.source}</p><small>{item.deadline ? `마감 ${time(item.deadline.minute)} · “${item.deadline.evidence}”` : '부탁 마감 미지정'}</small></>}
        {item.hold_reason && <p className="g-amber">{item.hold_reason}</p>}
        {item.video_place && <><p>{item.video_place.address || item.video_place.area}</p>
          {item.video_place.verification_status === 'candidate' && <small className="g-amber">영상 장면에서 추정한 후보예요. 확인된 장소는 아니에요.</small>}
          <div className="g-inline"><a href={item.video_place.map_url} target="_blank" rel="noreferrer">지도</a>
            {item.video_place.evidence_url && <a href={item.video_place.evidence_url} target="_blank" rel="noreferrer">영상 근거{item.video_place.scenes?.[0] && ` · ${stamp(item.video_place.scenes[0].start_sec)}`}</a>}</div></>}
        {item.saved_by && <small>{item.saved_by}의 찜</small>}
        {item.status === 'pending' && <button className="g-quiet" disabled={!connected || busy}
          onClick={() => void send({ kind: 'cancel', item_id: item.id }, '보관함에서 취소했어요.')}>취소</button>}
      </li>)}</ul> : <p className="g-muted">보관함이 비어 있어요.</p>}
    </section>
  </section>
}

function CandidateCard({ candidate, disabled, run }: { candidate: Candidate; disabled: boolean; run: (role: Role, action: object) => void }) {
  const allowed = ['chosen', 'eligible'].includes(candidate.verdict)
  const atBoundary = candidate.max_dwell_for_margin != null
  const measured = candidate.detour_source === 'kakao'
  // 관광지처럼 기본 체류 시간이 없는 실제 장소는 머물 시간을 직접 정합니다.
  const dwellChoices = candidate.verdict === 'dwell_needed' || (measured && candidate.dwell?.source === 'visit_override')
  return <article className={`g-candidate${allowed ? ' g-fit' : ''}`}>
    <div className="g-between"><h3>{candidate.name}</h3><span className="g-verdict">{candidate.verdict === 'chosen' ? '추천' : allowed ? '선택 가능' : '보류'}</span></div>
    {candidate.eta && <div className="g-candidate-eta"><strong>{eta(candidate.eta)}</strong><small>도착 예상 · 우회 +{candidate.detour_min}분</small></div>}
    {!candidate.eta && candidate.detour_min != null && <p>우회 +{candidate.detour_min}분</p>}
    {candidate.detour_min != null && <small className="g-muted">{measured ? '실제 길찾기로 구한 우회 시간' : '시연용 우회 시간'}</small>}
    {candidate.dwell && <p>{candidate.dwell.source === 'category_default' ? '기본 체류' : '이번 방문 체류'} {candidate.dwell.min}{candidate.dwell.max !== candidate.dwell.min && `~${candidate.dwell.max}`}분</p>}
    <p>{candidate.reason}</p>
    {atBoundary && <p className="g-amber">{candidate.max_dwell_for_margin}분까지 머물면 추천 기준을 충족해요.
      {candidate.max_dwell_for_promise != null && ` 약속 시각까지는 최대 ${candidate.max_dwell_for_promise}분이에요.`}</p>}
    {candidate.dwell && candidate.category === '카페' && <button className="g-quiet" disabled={disabled}
      onClick={() => run('passenger', { kind: 'dwell_choice', item_id: candidate.item_id, minutes: 5 })}>포장 5분</button>}
    {(atBoundary || dwellChoices) && <div className="g-inline">{[10, 15, 20].map((minutes) => <button key={minutes} className="g-quiet" disabled={disabled}
      onClick={() => run('passenger', { kind: 'dwell_choice', item_id: candidate.item_id, minutes })}>{minutes}분</button>)}</div>}
    {allowed && <button className="g-quiet" disabled={disabled}
      onClick={() => run('passenger', { kind: 'select', item_id: candidate.item_id })}>조수석에서 선택</button>}
  </article>
}

function DriverCard({ state, disabled, assistantActive, speaking, say, run, submitVoice, report }: {
  state: VehicleSnapshot; disabled: boolean; run: (role: Role, action: object) => void
  assistantActive: boolean; speaking: boolean; say: (text: string, force?: boolean) => void
  submitVoice: (audio: Blob) => Promise<void>; report: (text: string) => void
}) {
  const capture = usePushToTalk(submitVoice, report)
  const proposal = state.proposal
  const candidate = proposal?.candidate

  function answer(decision: string) {
    if (proposal) run('driver', { kind: 'decision', offer_id: proposal.id, version: proposal.version, decision })
  }

  const visit = state.visit
  return <section className="g-card g-driver">
    <div className="g-card-title"><CarFront size={21} /><h2>운전자</h2><span>{state.stopped ? '정차 중' : '주행 중'}</span></div>
    <div className="g-route" aria-label="시연 경로">
      <div><MapPin size={17} />{state.scene === 'save' || state.scene === 'outbound' ? '집' : '두물머리'}</div>
      <span className="g-route-line" />
      {visit && <><div className="g-route-stop"><MapPin size={17} />{visit.name}</div><span className="g-route-line" /></>}
      <div><MapPin size={17} />{state.scene === 'save' || state.scene === 'outbound' ? '두물머리' : '집'}</div>
    </div>
    {visit && <p className="g-handoff">모의 내비에 {visit.name} 경유지를 전달했어요.</p>}
    {proposal && candidate ? <div className="g-offer">
      <h3>{candidate.name}에 들를까요?</h3>
      {proposal.selected && <small>조수석이 선택했어요. 운전자의 응답을 기다려요.</small>}
      <p>우회 {candidate.detour_min}분{candidate.eta && ` · 도착 예상 ${eta(candidate.eta)}`}</p>
      <div className="g-inline">
        <button className="g-primary" onClick={() => answer('accept')} disabled={disabled || capture.status !== 'idle'}>경유 승인</button>
        <button onClick={() => answer('decline')} disabled={disabled || capture.status !== 'idle'}>거절</button>
        <button className="g-icon-btn" onClick={() => say(offerLine(candidate), true)}
          disabled={disabled || speaking || capture.status !== 'idle'}><Volume2 size={16} />{speaking ? '안내 중' : '다시 듣기'}</button>
      </div>
      <button className="g-icon-btn g-ptt" type="button" disabled={disabled || assistantActive || speaking || capture.status === 'checking'}
        onPointerDown={(event) => {
          if (!event.isPrimary || event.button !== 0) return
          event.currentTarget.setPointerCapture(event.pointerId)
          void capture.start()
        }}
        onPointerUp={() => void capture.end()} onPointerCancel={() => void capture.end(true)}
        onLostPointerCapture={() => void capture.end(true)}
        onKeyDown={(event) => {
          if (event.key !== ' ' && event.key !== 'Enter') return
          event.preventDefault()
          if (!event.repeat) void capture.start()
        }}
        onKeyUp={(event) => {
          if (event.key !== ' ' && event.key !== 'Enter') return
          event.preventDefault()
          void capture.end()
        }}><Mic size={16} />{
          capture.status === 'opening' ? '마이크 준비 중' : capture.status === 'recording' ? '듣는 중 · 응 또는 아니' :
          capture.status === 'checking' ? '음성 확인 중' : assistantActive ? '자비스 대화 중' : '누르고 말하기'}</button>
    </div> : !visit && <p className="g-muted">{state.stopped ? '승인을 기다리는 경유지 제안이 없어요.' : '정차하면 경유지 제안을 열어요.'}</p>}
  </section>
}

function VisitCard({ visit, disabled, action, report }: { visit: Visit; disabled: boolean; action: Command; report: (text: string) => void }) {
  const [minutes, setMinutes] = useState(10)
  const [op, setOp] = useState('extend')
  const [preview, setPreview] = useState<Visit | null>(null)
  const [busy, setBusy] = useState(false)
  const shown = preview ?? visit
  const finished = visit.departed_at != null

  async function change(previewOnly: boolean) {
    setBusy(true)
    try {
      const result = await action(previewOnly ? 'passenger' : 'driver', {
        kind: 'dwell', visit_id: visit.id, version: visit.version, minutes, op, preview: previewOnly,
      })
      setPreview(result.preview ?? null)
      if (!previewOnly) report('체류 시간을 확정했어요.')
    } catch (error) {
      report(error instanceof Error ? error.message : '체류 시간을 바꿀 수 없어요.')
    } finally { setBusy(false) }
  }

  return <section className="g-card g-visit">
    <div className="g-card-title"><Clock3 size={19} /><h2>{visit.name} 체류</h2><span>{preview ? '미리보기' : finished ? '출발 확인' : visit.arrived_at == null ? '방문 전' : '방문 중'}</span></div>
    <div className="g-visit-info">
      <div><small>예상 귀가</small><strong>{shown.eta == null ? eta(shown.eta_range) : time(shown.eta)}</strong></div>
      {shown.planned_departure != null && !finished && <div><small>계획 출발</small><strong>{time(shown.planned_departure)}</strong></div>}
      <div><small>체류 계획</small><strong>{shown.dwell.min}{shown.dwell.max !== shown.dwell.min && `~${shown.dwell.max}`}분</strong></div>
    </div>
    {shown.departure_unconfirmed && <p className="g-amber">출발 확인 전 · 지금 출발하면 {shown.eta != null && time(shown.eta)} 도착</p>}
    {shown.promise_note && <p>{shown.promise_note}</p>}
    {!finished && <>
      <div className="g-inline">
        <select aria-label="체류 변경 방식" value={op} onChange={(event) => { setOp(event.target.value); setPreview(null) }}>
          <option value="extend">더 머물기</option><option value="set_total">총 체류 시간</option>
          {visit.arrived_at != null && <option value="depart_in">지금부터 출발까지</option>}
        </select>
        <label className="g-inline"><input aria-label="변경할 분" type="number" min={0} max={180} value={minutes}
          onChange={(event) => { setMinutes(Number(event.target.value)); setPreview(null) }} />분</label>
        <button disabled={disabled || busy} onClick={() => void change(true)}>조수석 미리보기</button>
        <button className="g-primary" disabled={disabled || busy} onClick={() => void change(false)}>운전자 확정</button>
        {preview && <button className="g-quiet" onClick={() => setPreview(null)}>미리보기 취소</button>}
      </div>
      {visit.arrived_at != null && <button className="g-quiet" disabled={disabled || busy} onClick={() => void action('driver', {
        kind: 'depart', visit_id: visit.id, version: visit.version,
      }).catch((error: Error) => report(error.message))}>실제 출발 확인</button>}
    </>}
  </section>
}

function LiveClock({ clock }: { clock: VehicleSnapshot['clock'] }) {
  const [minute, setMinute] = useState(clock.minute)
  useEffect(() => {
    setMinute(clock.minute)
    if (!clock.running) return
    const start = performance.now()
    const timer = setInterval(() => setMinute(Math.min(1439, clock.minute + Math.floor((performance.now() - start) * clock.speed / 60000))), 250)
    return () => clearInterval(timer)
  }, [clock])
  return <span className="g-clock"><Clock3 size={16} />{clock.day ? '토' : '금'} {time(minute)}<small>{clock.running ? `${clock.speed}배속` : '일시정지'}</small></span>
}

function HostView({ host, onLeave }: { host: Host; onLeave: () => void }) {
  const vehicle = useRoom<VehicleSnapshot>(host.id, host.roles.presenter)
  const family = useRoom(host.id, host.roles.family)
  const state = vehicle.state
  const [feedback, setFeedback] = useState('')
  const [inviteShown, setInviteShown] = useState(false)
  const [assistantActive, setAssistantActive] = useState(false)
  const [talking, setTalking] = useState(false)
  const narrator = useNarrator(setFeedback)
  const marks = useRef<Marks | null>(null)
  // 자비스가 발화 시작을 감지하면 영상 카드가 그 순간의 재생 위치를 고정합니다.
  const shot = useRef<(() => void) | null>(null)
  const speechStarted = useCallback(() => shot.current?.(), [])
  // "여기 어디야?"처럼 장면의 장소를 묻는 말이면 영상 카드가 바로 분석을 시작합니다.
  const asker = useRef<((text: string) => void) | null>(null)
  const userLine = useCallback((text: string) => { if (isPlaceQuestion(text)) asker.current?.(text) }, [])
  const { say, silence } = narrator
  const replies = family.state && family.state.round_id === state?.round_id ? family.state.notices : null
  const invite = `${location.origin}/gilmok/#guest=${host.id}.${host.invite}`

  // 화면이 바뀔 때마다 달라진 내용을 먼저 말해 줍니다. 안내를 꺼 두어도 어디까지 말했는지는 계속 따라갑니다.
  useEffect(() => {
    if (!state) return
    // 새로 고친 직후처럼 사용자가 아직 화면을 누르지 않았으면 브라우저가 음성 재생을 막습니다.
    const intro = marks.current !== null || Boolean(navigator.userActivation?.hasBeenActive)
    const result = narrate(marks.current, state, replies, intro)
    marks.current = result.marks
    if (result.restart) silence()
    result.lines.forEach((line) => say(line))
  }, [state, replies, say, silence])

  const action: Command = (role, body) => {
    if (!state || role === 'guest') return Promise.reject(new Error('시연 회차가 연결되어 있지 않아요.'))
    return call(`${demoAPI}/${host.id}/actions`, { token: host.roles[role], body: { ...body, round_id: state.round_id } })
  }
  function run(role: Role, command: object) {
    setFeedback('')
    void action(role, command).catch((error: Error) => setFeedback(error.message))
  }

  async function voice(audio: Blob) {
    if (!state?.proposal) throw new Error('승인을 기다리는 제안이 없어요.')
    const query = new URLSearchParams({ round_id: state.round_id, offer_id: state.proposal.id, version: String(state.proposal.version) })
    const result = await call<{ transcript: string }>(`${demoAPI}/${host.id}/voice?${query}`, { token: host.roles.driver, audio })
    setFeedback(`운전자 응답 · “${result.transcript}”`)
  }

  if (!state) return <div className="g-card g-start">
    <p role="status">{vehicle.error || '시연 세션에 연결하고 있어요.'}</p>
    {vehicle.error && <button onClick={onLeave}>새 세션으로 돌아가기</button>}
  </div>

  const next = sceneOrder[sceneOrder.indexOf(state.scene) + 1]
  const returning = sceneOrder.indexOf(state.scene) >= 2
  const online = vehicle.online
  const candidates = rankCandidates(state.comparison)
  const savedMapUrls = new Set(state.items.flatMap((item) => item.video_place && item.status !== 'cancelled' ? [item.video_place.map_url] : []))
  const savedPlaceIds = new Set(state.items.flatMap((item) => item.video_place?.place_id && item.status !== 'cancelled' ? [item.video_place.place_id] : []))
  const saveVideoPlace = (analysisId: string, candidateId: string, placeId?: string) =>
    action('family', { kind: 'save_video_place', analysis_id: analysisId, candidate_id: candidateId, ...(placeId ? { place_id: placeId } : {}) })
  return <>
    <VideoPlayer endpoint={`${demoAPI}/${host.id}`} token={host.roles.family} roundId={state.round_id} connected={online}
      analysis={state.scene_analysis} timeline={state.scene_timeline} ducked={talking || narrator.speaking} shot={shot} asker={asker} save={saveVideoPlace} savedMapUrls={savedMapUrls} />
    <div className="g-assistant-grid">
      <TravelAssistant key={`voice-${state.round_id}`} connected={online} onActive={setAssistantActive} onTalking={setTalking}
        onSpeechStart={speechStarted} onUserLine={userLine} speaker={narrator.assistant} endpoint={{
        url: `${demoAPI}/${host.id}/assistant?${new URLSearchParams({ round_id: state.round_id })}`, token: host.roles.driver,
      }} />
      <VideoFinder key={`video-${state.round_id}`} analysis={state.video_analysis} connected={online} savedMapUrls={savedMapUrls}
        savedPlaceIds={savedPlaceIds} ducked={talking || narrator.speaking}
        analyze={(question) => call<VideoAnalysis>(`${demoAPI}/${host.id}/video-analysis`, { token: host.roles.family, body: { ...question, round_id: state.round_id } })}
        editScene={(analysisId, edit) => call<SceneEditResult>(`${demoAPI}/${host.id}/scene-edits`,
          { token: host.roles.family, body: { ...edit, analysis_id: analysisId, round_id: state.round_id } })}
        save={saveVideoPlace} />
    </div>
    <section className="g-scene">
      <div><p className="g-kicker">토요일 하루</p><h1>{scenes[state.scene][0]}</h1><p>{scenes[state.scene][1]}</p></div>
      <div className="g-cluster">
        <div className="car-gear" role="img" aria-label={state.stopped ? '기어 P · 정차 중' : '기어 D · 주행 중'}>
          {['P', 'R', 'N', 'D'].map((gear) => <span key={gear} data-on={gear === (state.stopped ? 'P' : 'D')}>{gear}</span>)}
        </div>
        <LiveClock clock={state.clock} />
      </div>
    </section>
    <div className="g-controls g-card" aria-label="시연 조작">
      <ol className="g-steps">{sceneOrder.map((scene) => <li key={scene} aria-current={scene === state.scene ? 'step' : undefined}>{scenes[scene][0]}</li>)}</ol>
      <div className="g-inline">
        {next && <button className="g-primary g-icon-btn" disabled={!online || (next === 'visit' && !state.visit)}
          onClick={() => run('presenter', { kind: 'scene', scene: next })}>{scenes[next][0]} <ArrowRight size={16} /></button>}
        <button disabled={!online || Boolean(state.proposal)} onClick={() => run('presenter', { kind: 'clock', running: !state.clock.running })}>
          {state.clock.running ? '시계 멈추기' : '시계 재생'}</button>
        {state.scene !== 'save' && <button disabled={!online} onClick={() => run('presenter', { kind: 'vehicle', stopped: !state.stopped })}>
          {state.stopped ? '주행으로 전환' : '정차로 전환'}</button>}
        {returning && <button aria-pressed={Boolean(state.delay)} disabled={!online} onClick={() => run('presenter', { kind: 'traffic', delay_min: state.delay ? 0 : 5 })}>
          {state.delay ? `교통 +${state.delay}분 해제` : '교통 지연 +5분'}</button>}
        <button className="g-icon-btn" aria-pressed={narrator.enabled} onClick={narrator.toggle}>
          {narrator.enabled ? <Volume2 size={16} /> : <VolumeX size={16} />}음성 안내 {narrator.enabled ? '켜짐' : '꺼짐'}</button>
        <button className="g-icon-btn" onClick={() => setInviteShown(!inviteShown)}><Link2 size={16} />평가자 초대</button>
        <button className="g-icon-btn g-quiet" disabled={!online} onClick={() => run('presenter', { kind: 'reset' })}><RotateCcw size={15} />회차 초기화</button>
      </div>
      {inviteShown && <div className="g-invite"><label htmlFor="g-invite">이 PC에서 열 수 있는 평가자 링크</label>
        <div className="g-inline"><input id="g-invite" value={invite} readOnly onFocus={(event) => event.currentTarget.select()} />
          <a href={invite} target="_blank" rel="noopener noreferrer">새 탭에서 열기</a></div></div>}
    </div>
    {(!online || feedback) && <p className="g-message" role="status">{!online ? vehicle.error || '서버에 다시 연결하고 있어요.' : feedback}</p>}
    <div className="g-grid">
      <div className="g-vehicle">
        {returning && state.promise && <section className="g-card g-timing" aria-label="귀가 기준">
          <div><small>직행 예상 귀가</small><strong>{time(state.direct_eta)}</strong></div>
          <div><small>가족 귀가 약속</small><strong>{time(state.promise.minute)}</strong></div>
          <div><small>추천 상한 · 여유 {state.margin_min}분</small><strong>{time(state.promise.minute - state.margin_min)}</strong></div>
        </section>}
        <div className="g-cabin">
          <DriverCard key={`${state.round_id}-${state.proposal?.id ?? 'no-offer'}`} state={state} disabled={!online}
            assistantActive={assistantActive} speaking={narrator.speaking} say={say} run={run} submitVoice={voice} report={setFeedback} />
          <section className="g-card g-passenger">
            <div className="g-card-title"><ShoppingBasket size={20} /><h2>조수석 후보</h2></div>
            {state.route_basis && state.scene === 'return' && <p className="g-muted g-held">찜한 곳의 우회 시간은 {state.route_basis.origin}에서 {state.route_basis.home}까지
              자동차로 가는 길({state.route_basis.direct_min}분) 기준이에요. {new Date(state.route_basis.measured_at).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' })}에 확인했어요.</p>}
            {candidates.length > 1 && candidates.every((row) => !['chosen', 'eligible'].includes(row.verdict)) &&
              <p className="g-amber g-held">모든 후보를 보류했어요.</p>}
            {candidates.length ? candidates.map((candidate) => <CandidateCard key={candidate.item_id} candidate={candidate}
              disabled={!online || !state.stopped || Boolean(state.visit)} run={run} />) : <p className="g-muted">이 장면에서 비교할 후보가 없어요.</p>}
          </section>
        </div>
        {state.visit?.scene === 'return' && <VisitCard key={`${state.round_id}-${state.visit.id}-${state.visit.version}`} visit={state.visit}
          disabled={!online || !state.stopped} action={action} report={setFeedback} />}
      </div>
      <FamilyPhone key={state.round_id} state={family.state} connected={family.online && family.state?.round_id === state.round_id} guest={false} action={action} />
    </div>
  </>
}

function GuestView({ id, invite }: { id: string; invite: string }) {
  const key = `gilmok-guest-${id}`
  const [token, setToken] = useState(() => readStorage<string>(key))
  const [error, setError] = useState('')
  const [joining, setJoining] = useState(false)
  const guest = useRoom(id, token ?? undefined)

  async function join() {
    setJoining(true)
    setError('')
    try {
      const result = await call<{ token: string }>(`${demoAPI}/${id}/join`, { body: { invite } })
      sessionStorage.setItem(key, JSON.stringify(result.token))
      setToken(result.token)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '평가자 세션을 열 수 없어요.')
    } finally { setJoining(false) }
  }

  return <div className="g-guest">
    {token && guest.state ? <FamilyPhone key={guest.state.round_id} state={guest.state} connected={guest.online} guest
      action={(_, body) => call(`${demoAPI}/${id}/actions`, { token, body: { ...body, round_id: guest.state?.round_id } })} />
      : token ? <p className="g-card" role="status">평가자 화면에 연결하고 있어요.</p>
      : <section className="g-card g-start"><h1>길목 평가자 체험</h1><p>가족에게 부탁을 보내고 내 부탁의 회신을 확인할 수 있어요.</p>
        <button disabled={joining} className="g-primary" onClick={() => void join()}>평가자 입장</button></section>}
    {(error || guest.error) && <p className="g-message" role="status">{error || guest.error}</p>}
  </div>
}

export function Gilmok() {
  const [host, setHost] = useState(() => readStorage<Host>('gilmok-host'))
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState('')
  const guest = /^#guest=([0-9a-f]{32})\.([A-Za-z0-9_-]{32})$/.exec(location.hash)

  async function start() {
    setStarting(true)
    try {
      const room = await call<Host>(demoAPI, { body: {} })
      sessionStorage.setItem('gilmok-host', JSON.stringify(room))
      setHost(room)
      setError('')
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '길목 시연을 열 수 없어요.')
    } finally { setStarting(false) }
  }

  return <div className="g-app">
    <header className="g-header"><div>
      <div className="g-brand"><span><MapPin size={22} /></span><strong>길목</strong><small>로컬 시뮬레이터</small></div>
    </div></header>
    <main className="g-shell">
      {guest ? <GuestView id={guest[1]} invite={guest[2]} /> : host ? <HostView host={host} onLeave={() => {
        sessionStorage.removeItem('gilmok-host')
        setHost(null)
      }} /> : <section className="g-card g-start">
        <p className="g-kicker">양평 나들이</p><h1>길목 시뮬레이션</h1>
        <p>자비스와 대화하고, 영상 속 장소를 찾아 길목 보관함에 저장해 보세요. 양평 나들이에서 경유와 귀가 회신도 체험할 수 있어요.</p>
        <button className="g-primary g-icon-btn" onClick={() => void start()} disabled={starting}>시연 시작 <ArrowRight size={16} /></button>
        {error && <p className="g-message" role="alert">{error}</p>}
      </section>}
    </main>
    {!guest && <Dock current="gilmok" />}
  </div>
}
