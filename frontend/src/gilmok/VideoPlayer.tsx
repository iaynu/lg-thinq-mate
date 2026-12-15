import { useCallback, useEffect, useRef, useState, type FormEvent, type RefObject } from 'react'
import { Eye, EyeOff, MonitorPlay, ScanSearch, X } from 'lucide-react'
import { call, type Clue, type SceneAnalysis, type ScenePlace, type SceneTimeline, type TimelineStop, type Verification } from './api'
import { parseVideoId, stamp, startSeconds, stopIndexAt, type PlaybackSnapshot, type PlayerState, type Reading, type SnapshotReason } from './playback'
import { usePlaybackContext } from './usePlaybackContext'
import { useFrameCapture, type FrameShot } from './useFrameCapture'

const stateLabels: Record<PlayerState, string> = {
  unstarted: '재생 대기', playing: '재생 중', paused: '일시정지', buffering: '불러오는 중', ended: '재생 끝', cued: '재생 대기',
}
const clueLabels: Record<Clue['type'], string> = {
  sign: '간판·표지', caption: '화면 자막', speech: '음성', landmark: '랜드마크', architecture: '건축물', terrain: '지형', other: '기타',
  coast: '해안', vegetation: '식생', road: '도로', infrastructure: '시설', text: '글자',
}
const verified: Record<Verification, string> = {
  verified: '확인됨', candidate: '추정 후보', ambiguous: '여러 곳과 일치', unknown: '확인 불가', error: '오류',
}
const headline: Record<Verification, string> = {
  verified: '이 장면의 장소를 확인했어요.',
  candidate: '아직 확인된 장소는 아니에요. 근거를 보고 판단해 주세요.',
  ambiguous: '후보가 여러 곳이라 하나로 확정하지 않았어요.',
  unknown: '이 장면만으로는 장소를 확인하지 못했어요.',
  error: '장면을 분석하지 못했어요.',
}
const mapNotes: Record<ScenePlace['map_match'], string> = {
  matched: '', none: '지도에서 같은 이름의 장소를 찾지 못했어요.',
  unavailable: '지도 검증을 쓸 수 없어 주소를 확인하지 못했어요.',
  multiple: '같은 이름의 장소가 여러 곳이에요. 지도에서 직접 확인해 주세요.',
  pending: '지도에서 확인하고 있어요.',
}
const methods = { kakao: '카카오 지도', web_search: '웹 검색', none: '검증 없음' }
const evidenceLabels: Record<TimelineStop['evidence_type'], string> = { sign: '간판', caption: '자막', speech: '말', inferred: '추정' }
const modeLabels: Record<SceneAnalysis['analysis_mode'], string> = { timeline: '영상 동선에서 찾음', current_frame: '화면을 읽음', current_scene: '영상 구간을 분석함' }
// 말을 시작한 뒤 이 시간 안에 "여기 어디야?"가 인식되면 말을 시작한 순간의 장면으로 묻습니다.
const SPEECH_WINDOW_MS = 30_000
const levels = { strong: '명시적 근거', medium: '보조 근거', weak: '약한 근거', visual: '풍경으로 추정' }
// 풍경으로 추정한 위치의 범위. 시·군 단위 추정은 장소가 아니라서 찜으로 저장하지 않습니다.
const geoLevels = { spot: '특정 장소 추정', area: '주변 구역 추정', region: '시·군 단위 추정' }
const presence: Record<ScenePlace['presence'], string> = {
  shown: '화면에 나온 곳', mentioned: '말이나 자막으로만 언급된 곳', earlier: '질문하기 전 앞 장면에 나온 곳',
}

function deviceId() {
  try {
    const saved = sessionStorage.getItem('gilmok-device')
    if (saved) return saved
    const created = crypto.randomUUID()
    sessionStorage.setItem('gilmok-device', created)
    return created
  } catch {
    return 'browser'
  }
}

function routeStatus(timeline: SceneTimeline, places: number) {
  if (timeline.status === 'processing') return `정리 중 · ${timeline.chunks_done}/${timeline.chunks_total}구간`
  if (timeline.status === 'error') return '동선을 정리하지 못했어요'
  if (timeline.status === 'partial') return timeline.limited ? `${places}곳 · 긴 영상이라 지금 위치 주변만` : `${places}곳 · 일부 구간은 읽지 못했어요`
  return `${places}곳`
}

/** 영상을 열 때 만든 장소 타임라인. 누르면 그 장면으로 이동합니다. */
function Route({ timeline, time, seek }: { timeline: SceneTimeline; time: number | null; seek: (seconds: number) => void }) {
  const list = useRef<HTMLOListElement>(null)
  const current = time == null ? -1 : stopIndexAt(timeline.segments, time)
  const stops = timeline.segments.map((stop, index) => ({ stop, index })).filter(({ stop }) => stop.place)
  useEffect(() => {
    const box = list.current
    const item = box?.querySelector<HTMLElement>('[data-current="true"]')
    if (box && item) box.scrollTop = item.offsetTop - box.clientHeight / 2 + item.clientHeight / 2
  }, [current])
  return <div className="g-vroute">
    <div className="g-vroute-head"><strong>이 영상의 동선</strong><span className="g-muted" role="status">{routeStatus(timeline, stops.length)}</span></div>
    <p className="g-muted">영상의 간판·자막·말로 정리한 추정 동선이에요. 누르면 그 장면으로 이동해요.</p>
    {stops.length > 0 && <ol ref={list}>{stops.map(({ stop, index }) =>
      <li key={`${stop.start_sec}-${index}`} data-current={index === current} data-moving={stop.moving}>
        <button type="button" onClick={() => seek(stop.start_sec)} aria-label={`${stamp(stop.start_sec)} ${stop.place} 장면으로 이동`}>{stamp(stop.start_sec)}</button>
        <span>{stop.place}{stop.region && <small> · {stop.region}</small>}</span>
        <span className="g-badge" data-kind={stop.moving ? 'moving' : stop.carried ? 'carried' : stop.evidence_type}>
          {stop.moving ? '이동 중' : stop.carried ? '이어짐(추정)' : evidenceLabels[stop.evidence_type]}</span>
      </li>)}</ol>}
  </div>
}

function Evidence({ items, url }: { items: Clue[]; url: string }) {
  return <ul className="g-evidence">{items.map((item, index) => <li key={index}>
    <span>{clueLabels[item.type]}{item.timestamp_sec != null && <> · <a href={`${url}&t=${Math.floor(item.timestamp_sec)}s`}
      target="_blank" rel="noreferrer">{stamp(item.timestamp_sec)}</a></>}</span>
    <p>{item.text ? `“${item.text}”` : item.description}{item.text && item.description ? ` (${item.description})` : ''}</p>
  </li>)}</ul>
}

/**
 * 길목 안에서 영상을 보면서 "이 장면 어디야?"를 묻는 카드.
 * 질문한 순간의 재생 위치를 고정해 두고, 그 구간만 분석을 요청합니다.
 */
export function VideoPlayer({ endpoint, token, roundId, connected, analysis, timeline, ducked, shot, asker, save, savedMapUrls }: {
  endpoint: string; token: string; roundId: string; connected: boolean; analysis?: SceneAnalysis | null
  timeline?: SceneTimeline | null; ducked: boolean
  shot: RefObject<(() => void) | null>; asker: RefObject<((text: string) => void) | null>
  save: (analysisId: string, candidateId: string) => Promise<{ duplicate?: boolean }>; savedMapUrls: Set<string>
}) {
  const [url, setUrl] = useState('')
  const [notice, setNotice] = useState('')
  const [working, setWorking] = useState(false)
  const [saving, setSaving] = useState<string | null>(null)
  const [question, setQuestion] = useState<PlaybackSnapshot | null>(null)
  const lastVideo = useRef('')
  const box = useRef<HTMLDivElement>(null)
  // 말을 시작한 순간에 잡아 둔 화면. 질문을 보낼 때까지 메모리에만 둡니다.
  const held = useRef<{ id: string; at: number; frames: FrameShot[] } | null>(null)

  const report = useCallback(async (reading: Reading | null, snapshot?: SnapshotReason) => {
    if (reading) lastVideo.current = reading.video_id
    if (!lastVideo.current) return null
    const body = reading
      ? { ...reading, snapshot, captured_at: new Date().toISOString() }
      : { video_id: lastVideo.current, current_time_sec: 0, player_state: 'closed' }
    const result = await call<{ snapshot: PlaybackSnapshot | null }>(`${endpoint}/playback`, {
      token, body: { ...body, device_id: deviceId(), round_id: roundId },
    })
    return result.snapshot
  }, [endpoint, token, roundId])
  const playback = usePlaybackContext(report, ducked)
  const { capture, reading, video, read } = playback
  const screen = useFrameCapture(box, () => read()?.current_time_sec ?? null)
  const { moment } = screen
  const watching = screen.state === 'on'
  // 지난 회차에서 고정해 둔 질문 시점은 새 회차에서 쓸 수 없습니다.
  useEffect(() => { setQuestion(null); held.current = null }, [roundId])

  // 사용자가 말을 시작한 순간의 재생 위치를 고정합니다. 답을 기다리는 동안 장면이 넘어가도 이 시각으로 분석합니다.
  useEffect(() => {
    shot.current = () => {
      const at = Date.now()
      // 화면 인식이 켜져 있으면 그 순간의 화면도 같이 잡아 둡니다. 재생 위치 보고와 동시에 진행합니다.
      const frames = watching ? moment().catch(() => []) : Promise.resolve([])
      void capture('speech_started').then(async (snapshot) => {
        if (!snapshot) return
        held.current = { id: snapshot.id, at, frames: await frames }
        setQuestion(snapshot)
      }).catch(() => undefined)
    }
    return () => { shot.current = null }
  }, [capture, shot, watching, moment])

  function open(event: FormEvent) {
    event.preventDefault()
    const id = parseVideoId(url)
    setNotice(id ? '' : '공개 YouTube 영상의 HTTPS 링크를 입력해 주세요.')
    if (!id) return
    setQuestion(null)
    playback.open(id, startSeconds(url))
  }

  async function ask(snapshot?: PlaybackSnapshot, text = '여기 어디야?') {
    setNotice('')
    setWorking(true)
    try {
      // 화면 인식이 켜져 있으면 질문한 순간의 화면 몇 장만 보내고, 아니면 그 시각 앞 구간 영상을 분석합니다.
      const frames = snapshot
        ? (held.current?.id === snapshot.id ? held.current.frames : [])
        : watching ? await moment() : []
      const target = snapshot ?? await capture('manual')
      if (!target) throw new Error('영상이 준비되면 다시 눌러 주세요.')
      await call<SceneAnalysis>(`${endpoint}/scene-analysis`, {
        token, body: {
          round_id: roundId, snapshot_id: target.id, question: text.slice(0, 200),
          ...(frames.length ? { analysis_mode: 'current_frame', frames } : { analysis_mode: 'current_scene' }),
        },
      })
      if (snapshot) { setQuestion(null); held.current = null }
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '장면을 분석하지 못했어요.')
    } finally { setWorking(false) }
  }
  const asking = useRef(ask)
  asking.current = ask

  // 음성으로 "여기 어디야?"라고 물으면 말을 시작한 순간의 장면으로 바로 분석합니다.
  useEffect(() => {
    asker.current = (text: string) => {
      if (!connected || !reading || working) return
      const recent = held.current && Date.now() - held.current.at <= SPEECH_WINDOW_MS ? question : null
      void asking.current(recent ?? undefined, text)
    }
    return () => { asker.current = null }
  }, [asker, connected, reading, working, question])

  async function select(analysisId: string, id: string) {
    setNotice('')
    setSaving(id)
    try {
      const result = await save(analysisId, id)
      setNotice(result.duplicate ? '이미 길목 보관함에 있어요.' : '길목 보관함에 장소를 저장했어요.')
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '장소를 저장하지 못했어요.')
    } finally { setSaving(null) }
  }

  // 다른 영상의 분석 결과를 지금 영상의 답처럼 보여 주지 않습니다.
  const result = analysis && (!video || analysis.video_id === video.id) ? analysis : null
  const route = timeline && video && timeline.video_id === video.id ? timeline : null
  const loading = working || result?.status === 'processing'
  const metrics = result?.metrics
  const segments = result?.analyzed_segments ?? []

  return <section className="g-card g-watch" aria-label="영상 보면서 장소 묻기">
    <div className="g-card-title"><MonitorPlay size={20} /><h2>영상 보면서 묻기</h2>
      {reading && <span role="status">{stateLabels[reading.player_state]} · {stamp(reading.current_time_sec)}
        {reading.duration_sec ? ` / ${stamp(reading.duration_sec)}` : ''}</span>}
    </div>
    <div className="g-watch-body">
      <div className="g-watch-screen">
        <div className="g-player" data-empty={!video} ref={box}>
          <div ref={playback.frame} />
          {!video && <p>공개 YouTube 영상 링크를 열면 여기에서 재생돼요.<br />보다가 궁금한 장면에서 “이 장면 어디야?”를 눌러 보세요.</p>}
        </div>
        <form onSubmit={open}>
          <label htmlFor="g-watch-url">공개 YouTube 영상 링크</label>
          <div className="g-inline">
            <input id="g-watch-url" type="url" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://youtu.be/…" maxLength={500} required />
            <button className="g-icon-btn" disabled={!connected || !url.trim()}><MonitorPlay size={16} />영상 열기</button>
            {video && <button type="button" className="g-icon-btn g-quiet" onClick={() => { playback.close(); setQuestion(null) }}><X size={15} />닫기</button>}
          </div>
        </form>
        {playback.error && <p className="g-message" role="alert">{playback.error}</p>}
        <div className="g-capture">
          {screen.state === 'unsupported'
            ? <p className="g-muted">화면 인식은 데스크톱 Chrome·Edge에서만 쓸 수 있어요. 지금은 영상 구간 분석으로 답해요.</p>
            : <>
              <button type="button" className="g-icon-btn g-quiet" disabled={!video || screen.state === 'starting'}
                onClick={() => void (watching ? screen.stop() : screen.start())} aria-pressed={watching}>
                {watching ? <><EyeOff size={15} />화면 인식 끄기</> : <><Eye size={15} />화면 인식 켜기</>}</button>
              <p className="g-muted">{watching
                ? '플레이어 영역만 최근 3초를 기억해요. 질문할 때 그 순간의 화면 1~2장만 보내요.'
                : '켜면 공유 창에서 이 탭을 골라 주세요. 화면을 바로 읽어 답이 빨라져요.'}</p>
            </>}
          {screen.error && <p className="g-message" role="alert">{screen.error}</p>}
          {watching && screen.blank && <p className="g-message" role="status">화면이 검게 잡혀요. 영상이 멈춰 있거나 보호된 영상일 수 있어요. 이때는 영상 구간 분석으로 답해요.</p>}
        </div>
      </div>

      <div className="g-watch-answer">
        <div className="g-inline">
          <button className="g-primary g-icon-btn g-ask" disabled={!connected || !reading || loading} onClick={() => void ask()}>
            <ScanSearch size={18} />이 장면 어디야?</button>
          {question && <button className="g-icon-btn" disabled={!connected || loading} onClick={() => void ask(question)}>
            방금 질문한 {stamp(question.current_time_sec)} 장면 분석</button>}
        </div>
        <p className="g-muted">영상을 열면 동선을 먼저 정리해 두고, 자비스에게 “여기 어디야?”라고 물으면 말하기 시작한 순간의 장면을 바로 찾아요. 동선이 없는 장면은 {watching ? '그 순간의 화면만' : '그 앞 장면 구간만'} 분석해요.</p>
        {notice && <p className="g-message" role="status">{notice}</p>}
        {loading && <p className="g-message" role="status">
          {result?.status === 'processing' ? `${stamp(result.target_timestamp_sec)} 장면을 확인하고 있어요.` : '장면을 확인하고 있어요.'} 잠시만 기다려 주세요.</p>}

        {result && result.status !== 'processing' && <div className="g-scene-result" data-status={result.verification_status}>
          <div className="g-between">
            <strong>{stamp(result.target_timestamp_sec)} 장면 · {result.snapshot_reason === 'speech_started' ? '질문을 시작한 순간' : '버튼을 누른 순간'}
              <small className="g-muted"> · {modeLabels[result.analysis_mode]}</small></strong>
            <span className="g-badge" data-status={result.verification_status}>{verified[result.verification_status]}</span>
          </div>
          <p>{result.status === 'error' ? result.message : headline[result.verification_status]}</p>
          {result.status !== 'error' && result.message && <p className="g-muted">{result.message}</p>}
          {result.scene_summary && <p className="g-muted">화면 요약 · {result.scene_summary}</p>}

          {result.candidates.length > 0 && <ul className="g-video-results">{result.candidates.map((place) => <li key={place.id}>
            <div className="g-between"><h3>{place.name}</h3>
              {place.source === 'visual_inference'
                ? <span className="g-badge" data-kind="visual">추정(시각 추론)</span>
                : <span className="g-badge" data-status={place.verification_status}>{verified[place.verification_status]}</span>}</div>
            <p>{place.source === 'visual_inference'
              ? `${place.geo_level ? geoLevels[place.geo_level] : '풍경으로 추정'} · ${place.category} · 확신 ${place.confidence_level === 'medium' ? '보통' : '낮음'}`
              : `${presence[place.presence]} · ${place.category} · ${levels[place.evidence_level]}`}</p>
            {place.address
              ? <p>{place.address}{place.address_source && <> <a href={place.address_source} target="_blank" rel="noreferrer">{place.address_source_title}</a></>}</p>
              : <p className="g-muted">{place.region && `${place.region} · `}{mapNotes[place.map_match]}</p>}
            {place.check_note && <p className="g-muted">확인 메모 · {place.check_note}</p>}
            <small>{place.source === 'visual_inference' ? '위치를 추정한 풍경 단서' : '영상에서 관찰한 근거'}</small>
            <Evidence items={place.evidence_items} url={result.url} />
            {place.reasoning && <p className="g-muted">모델의 추론 · {place.reasoning}</p>}
            <div className="g-inline"><a href={place.map_url} target="_blank" rel="noreferrer">지도 열기</a>
              {place.geo_level !== 'region' && <button disabled={!connected || Boolean(saving) || savedMapUrls.has(place.map_url) || place.verification_status === 'ambiguous'}
                onClick={() => void select(result.id, place.id)}>
                {savedMapUrls.has(place.map_url) ? '저장됨' : saving === place.id ? '저장 중' :
                  place.verification_status === 'ambiguous' ? '확인 후 저장' : place.verification_status === 'verified' ? '찜 저장' : '후보로 찜 저장'}</button>}</div>
          </li>)}</ul>}

          {result.status === 'no_place' && Boolean(result.observations?.length) && <>
            <small>화면에서 관찰한 것</small>
            <Evidence items={result.observations ?? []} url={result.url} />
          </>}

          <details className="g-dev">
            <summary>개발자 패널</summary>
            <dl>
              <div><dt>video_id</dt><dd>{result.video_id}</dd></div>
              <div><dt>질문 시점</dt><dd>{result.target_timestamp_sec}s · {result.snapshot_reason ?? '-'}</dd></div>
              <div><dt>지금 재생 위치</dt><dd>{reading ? `${reading.current_time_sec}s · ${reading.player_state}` : '-'}</dd></div>
              <div><dt>분석 모드</dt><dd>{result.analysis_mode}</dd></div>
              <div><dt>참고 영상 정보</dt><dd>{[result.context?.title, result.context?.chapter && `챕터: ${result.context.chapter}`].filter(Boolean).join(' · ') || '-'}</dd></div>
              <div><dt>요청 경로</dt><dd>버튼 또는 음성 인식 문장 → POST /scene-analysis (음성 함수 호출은 3단계)</dd></div>
              <div><dt>분석 구간</dt><dd>{segments.length ? segments.map((part) => `${part.level}단계 ${part.start_sec}–${part.end_sec}s @${part.fps}fps`).join(', ')
                : result.analyzed_frames?.length ? `화면 ${result.analyzed_frames.map((frame) => `${frame.time_sec}s`).join(', ')}`
                : result.timeline_stop ? `동선 ${stamp(result.timeline_stop.start_sec)}–${stamp(result.timeline_stop.end_sec)} · 근거 ${result.timeline_stop.evidence_type}${result.timeline_stop.evidence_sec != null ? ` @${stamp(result.timeline_stop.evidence_sec)}` : ''}` : '-'}</dd></div>
              <div><dt>영상 동선 생성</dt><dd>{route ? `${route.status} · ${route.metrics.api_calls}회 · ${route.metrics.input_tokens}/${route.metrics.output_tokens} 토큰 · ${route.metrics.estimated_cost_usd != null ? `$${route.metrics.estimated_cost_usd.toFixed(4)}` : '비용 추정 불가'} · ${route.metrics.fps}fps · ${route.metrics.chunk_sec}s 구간 · ${route.metrics.latency_ms} ms` : '-'}</dd></div>
              <div><dt>장소 확인</dt><dd>{result.verification ? `${methods[result.verification.method]} · ${result.verification.state === 'pending' ? '확인 중' : '완료'}` : '-'}</dd></div>
              <div><dt>재시도(범위 확장)</dt><dd>{metrics ? `${metrics.retry_count}회` : '-'}</dd></div>
              <div><dt>지연</dt><dd>{metrics ? `${metrics.latency_ms} ms${metrics.cache_hit ? ' (캐시)' : ''}` : '-'}</dd></div>
              <div><dt>모델 호출</dt><dd>{metrics ? `${metrics.api_calls}회 · ${metrics.model}${metrics.geo_model ? ` + 시각 추론 ${metrics.geo_model}` : ''}` : '-'}</dd></div>
              <div><dt>토큰(입력/출력)</dt><dd>{metrics && metrics.input_tokens != null ? `${metrics.input_tokens} / ${metrics.output_tokens}` : '집계 없음'}</dd></div>
              <div><dt>추정 비용</dt><dd>{metrics?.estimated_cost_usd != null ? `$${metrics.estimated_cost_usd.toFixed(6)} (공식 단가 기준 추정)` : '추정 불가'}</dd></div>
              <div><dt>검증 상태</dt><dd>{result.verification_status} · 작업 {result.status}{result.partial ? ' · 일부만 분석' : ''}</dd></div>
              <div><dt>후보별 근거</dt><dd>{result.candidates.length ? result.candidates.map((place) =>
                `${place.name}: ${place.evidence_level}/${place.map_match}/${place.confidence_level}`).join(', ') : '-'}</dd></div>
              <div><dt>정책</dt><dd>{metrics?.policy_version ?? '-'}</dd></div>
            </dl>
          </details>
        </div>}
        {route && <Route timeline={route} time={reading?.current_time_sec ?? null} seek={playback.seek} />}
      </div>
    </div>
  </section>
}
