import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { MapPin, Pause, Play, RotateCw, Search, Undo2 } from 'lucide-react'
import { call, type AnalysisMode, type ContentLibrary, type ContentVideo, type SceneEdit, type SceneEditResult, type VideoAnalysis, type VideoPlace, type VideoScene } from './api'
import { PlaceCandidateCard } from './PlaceCandidateCard'
import { SceneEditor } from './SceneEditor'
import { SceneReview } from './SceneReview'
import { parseVideoId, stamp } from './playback'
import { useClipPlayer, type ClipStatus } from './useClipPlayer'

export type VideoQuestion = { url: string; content_id?: string; analysis_mode?: AnalysisMode; duration_sec?: number; refresh?: boolean }

const modeLabels: Record<AnalysisMode, string> = {
  live: '영상 AI 분석', precomputed: '콘텐츠 DB', hybrid: 'DB 우선, 없으면 AI', public_info: '공개 정보 검색',
}
const sourceLabels: Record<NonNullable<VideoAnalysis['result_source']>, string> = {
  precomputed: '콘텐츠 DB(사전 분석)', live_ai: 'Gemini 영상 분석', public_info: '공개 영상 정보 검색', mock: '시험용 데이터',
}
const datasetLabels = { csv: '팀 콘텐츠 CSV', sample: '표본 데이터(팀 CSV 아님)', mock: '시험용 데이터' }
const clipLabels: Record<ClipStatus, string> = { idle: '대기', loading: '불러오는 중', playing: '재생 중', paused: '일시정지', ended: '구간 끝' }

export function VideoFinder({ analysis, connected, analyze, save, editScene, savedMapUrls, savedPlaceIds, ducked }: {
  analysis?: VideoAnalysis | null; connected: boolean; analyze: (question: VideoQuestion) => Promise<VideoAnalysis>
  save: (analysisId: string, candidateId: string, placeId?: string) => Promise<{ duplicate?: boolean; persisted?: boolean }>
  editScene: (analysisId: string, edit: SceneEdit) => Promise<SceneEditResult>
  savedMapUrls: Set<string>; savedPlaceIds: Set<string>; ducked: boolean
}) {
  const [url, setUrl] = useState('')
  const [library, setLibrary] = useState<ContentLibrary | null>(null)
  const [override, setOverride] = useState<AnalysisMode | null>(null)
  const [startedAt, setStartedAt] = useState<number | null>(null)
  const [elapsed, setElapsed] = useState(0)
  const [saving, setSaving] = useState<string | null>(null)
  const [notice, setNotice] = useState('')
  const [editing, setEditing] = useState<{ analysisId: string; placeId: string; scene: VideoScene | undefined } | null>(null)
  const [sending, setSending] = useState(false)
  const player = useClipPlayer(ducked)
  const loading = startedAt != null || analysis?.status === 'processing'
  const mode = override ?? library?.mode ?? 'live'
  const usesLibrary = mode === 'precomputed' || mode === 'hybrid'

  const refresh = useCallback(() => call<ContentLibrary>('/api/content/videos').then(setLibrary)
    .catch((error: Error) => setNotice(error.message)), [])
  useEffect(() => { void refresh() }, [refresh])
  useEffect(() => {
    if (startedAt == null) return
    setElapsed(0)
    const timer = setInterval(() => setElapsed(Math.floor((performance.now() - startedAt) / 1000)), 1000)
    return () => clearInterval(timer)
  }, [startedAt])

  async function find(question: VideoQuestion) {
    setNotice('')
    setStartedAt(performance.now())
    try {
      const id = parseVideoId(question.url)
      const known = library?.videos.find((video) => video.video_id === id)
      let duration: number | null = null
      // 실시간 분석은 영상 길이를 알아야 읽을 범위(비용)를 정할 수 있습니다.
      if (id && (mode === 'live' || mode === 'hybrid') && !known?.duration_sec) duration = await player.measure(id)
      else if (id) void player.cue(id)  // 플레이어가 늦게 떠도 장소 조회는 기다리지 않습니다.
      await analyze({ ...question, analysis_mode: mode, ...(duration ? { duration_sec: duration } : {}) })
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '영상 장소를 검색하지 못했어요.')
    } finally { setStartedAt(null) }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    void find({ url: url.trim() })
  }

  function choose(video: ContentVideo) {
    setUrl(video.video_url ?? '')
    void find({ url: video.video_url ?? '', content_id: video.content_id })
  }

  async function select(analysisId: string, id: string, placeId?: string) {
    setNotice('')
    setSaving(id)
    try {
      const result = await save(analysisId, id, placeId)
      setNotice(result.duplicate ? '이미 길목 보관함에 있어요.'
        : result.persisted === false ? '보관함에 넣었지만 파일에 남기지 못했어요. 서버를 끄면 사라질 수 있어요.' : '길목 보관함에 장소를 저장했어요.')
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '장소를 저장하지 못했어요.')
    } finally { setSaving(null) }
  }

  async function change(analysisId: string, edit: SceneEdit) {
    setNotice('')
    setSending(true)
    try {
      const result = await editScene(analysisId, edit)
      const done = { fix: '장면을 고쳤어요.', remove: '장면을 뺐어요.', hide: '장소 후보에서 뺐어요.', restore: 'AI가 찾은 결과로 되돌렸어요.' }[edit.op]
      setNotice(`${done}${!result.wish_updated ? '' : result.persisted ? ' 보관함의 찜에도 반영했어요.' : ' 보관함에도 반영했지만 파일에 남기지 못했어요.'}`)
      setEditing(null)
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '장면을 고치지 못했어요.')
    } finally { setSending(false) }
  }

  const play = (place: VideoPlace, scene: VideoScene) => void player.play({
    key: scene.scene_id, videoId: analysis?.video_id ?? '', name: place.name, start: scene.start_sec, end: scene.end_sec, file: scene.clip_url,
  })
  const clip = player.clip
  const metrics = analysis?.metrics
  // 다시 분석하면 장면 번호가 바뀌므로 열어 둔 편집 칸은 같은 분석에서만 씁니다.
  const target = editing && analysis?.status === 'ready' && editing.analysisId === analysis.id ? analysis.candidates.find((place) => place.id === editing.placeId) : undefined
  const registered = analysis ? library?.videos.find((video) => video.video_id === analysis.video_id) : undefined
  const typed = parseVideoId(url)
  const picked = typed ? library?.videos.find((video) => video.video_id === typed) : !url ? registered : undefined

  return <section className="g-card g-video-finder" aria-label="영상 속 장소 찾기">
    <div className="g-card-title"><MapPin size={20} /><h2>영상 속 장소 찾기</h2><span>{modeLabels[mode]}</span></div>
    <form onSubmit={submit}>
      {usesLibrary && Boolean(library?.videos.length) && <>
        <label htmlFor="g-content">등록된 영상</label>
        <select id="g-content" value={picked?.content_id ?? ''} disabled={!connected || loading} onChange={(event) => {
          const video = library?.videos.find((row) => row.content_id === event.target.value)
          if (video) choose(video)
        }}>
          <option value="" disabled>영상을 골라 주세요</option>
          {library?.videos.map((video) => <option key={video.content_id} value={video.content_id}>{video.video_title || video.video_id}</option>)}
        </select>
      </>}
      <label htmlFor="g-video">공개 YouTube 영상 링크</label>
      <div className="g-inline">
        <input id="g-video" type="url" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://youtu.be/…" maxLength={500} required />
        <button className="g-primary g-icon-btn" disabled={!connected || loading || !url.trim()}><Search size={16} />장소 찾기</button>
      </div>
    </form>

    <div className="g-clip" hidden={!player.opened}>
      <div className="g-player">
        <div ref={player.frame} hidden={Boolean(clip?.file)} />
        <video ref={player.media} hidden={!clip?.file} controls playsInline {...player.fileEvents} />
      </div>
      {clip && <div className="g-between">
        <p role="status"><strong>{clip.name}</strong> · {stamp(clip.start)}–{stamp(clip.end)} <span className="g-muted">
          {clipLabels[player.status]} · {Math.round(player.position)}/{Math.round(clip.end - clip.start)}초</span></p>
        <button type="button" className="g-icon-btn" disabled={player.status === 'loading'} onClick={player.toggle}>
          {player.status === 'playing' ? <><Pause size={15} />일시정지</> : <><Play size={15} />{player.status === 'ended' ? '다시 재생' : '재생'}</>}</button>
      </div>}
      {player.error && <p className="g-message" role="alert">{player.error}{clip && !clip.file && <> <a target="_blank" rel="noreferrer"
        href={`https://www.youtube.com/watch?v=${clip.videoId}&t=${Math.floor(clip.start)}s`}>YouTube에서 열기</a></>}</p>}
    </div>

    {target && analysis && editing && <SceneEditor key={`${target.id}-${editing.scene?.scene_id ?? 'new'}`} place={target} scene={editing.scene}
      duration={metrics?.duration_sec ?? null} busy={sending || !connected}
      preview={(start, end) => void player.play({ key: `preview-${target.id}`, videoId: analysis.video_id, name: `${target.name} 미리 보기`, start, end, file: null })}
      browse={(at) => void player.browse(analysis.video_id, at)} now={() => player.now(analysis.video_id)}
      submit={(edit) => void change(analysis.id, { ...edit, candidate_id: target.id })} close={() => setEditing(null)} />}

    {loading && <p className="g-message" role="status">{mode === 'precomputed' ? '콘텐츠 DB에서 장소를 찾고 있어요.'
      : mode === 'public_info' ? '영상 정보를 확인하고 있어요.' : 'AI가 영상을 보며 장소와 장면을 찾고 있어요.'}{startedAt != null && elapsed > 0 && ` ${elapsed}초 지났어요.`}</p>}
    {notice && <p className="g-message" role="status">{notice}</p>}
    {!loading && !notice && analysis && analysis.status !== 'ready' &&
      <p className="g-message" role={analysis.status === 'error' ? 'alert' : 'status'}>{analysis.message ?? '이 영상에서 장소를 확인하지 못했어요.'}</p>}

    {analysis?.status === 'ready' && <>
      <p className="g-video-title">{analysis.url ? <a href={analysis.url} target="_blank" rel="noreferrer">{analysis.title || '공개 YouTube 영상'}</a> : analysis.title}</p>
      {analysis.result_source === 'live_ai' && <div className="g-between">
        <p className="g-muted">AI가 영상을 보고 찾은 결과예요. 장면을 확인하고 찜해 주세요.
          {metrics?.covered_sec != null && metrics.duration_sec != null && metrics.covered_sec < metrics.duration_sec - 1 && ` 영상 앞 ${Math.round(metrics.covered_sec / 60)}분까지만 분석했어요.`}
          {Boolean(metrics?.failed_parts) && ' 일부 구간은 읽지 못했어요.'}
          {metrics?.scenes_incomplete && ' 일부 장면의 시간은 확인하지 못했어요. 장소 찾기를 다시 누르면 그 부분만 다시 확인해요.'}</p>
        <button type="button" className="g-icon-btn g-quiet" disabled={!connected || loading} onClick={() => void find({ url: analysis.url, refresh: true })}><RotateCw size={15} />다시 분석</button>
      </div>}
      {analysis.dataset === 'sample' && <p className="g-muted">기능 확인용 표본 데이터예요.</p>}
      <ul className="g-place-strip" tabIndex={0} aria-label={`장소 후보 ${analysis.candidates.length}곳`}>{analysis.candidates.map((place) =>
        <PlaceCandidateCard key={place.id} place={place} source={analysis.result_source} activeScene={clip?.key ?? null} playing={player.status === 'playing'}
          savedMapUrls={savedMapUrls} savedPlaceIds={savedPlaceIds} saving={saving === place.id}
          disabled={!connected || Boolean(saving) || sending} play={(scene) => play(place, scene)} save={(placeId) => void select(analysis.id, place.id, placeId)}
          editing={analysis.result_source !== 'live_ai' ? undefined : {
            open: target?.id === place.id,
            toggle: (scene) => setEditing(target?.id === place.id ? null : { analysisId: analysis.id, placeId: place.id, scene }),
            restore: () => void change(analysis.id, { candidate_id: place.id, op: 'restore' }),
          }} />)}</ul>
      {Boolean(analysis.hidden_places?.length) && <div className="g-inline g-hidden-places"><span className="g-muted">뺀 장소</span>{analysis.hidden_places?.map((row) =>
        <button type="button" key={row.id} className="g-icon-btn g-quiet g-place-chip" disabled={!connected || sending} onClick={() => void change(analysis.id, { candidate_id: row.id, op: 'restore' })}>
          <Undo2 size={13} />{row.name} 되돌리기</button>)}</div>}
    </>}

    {usesLibrary && registered?.source_type === 'youtube' && <SceneReview key={registered.video_id} videoId={registered.video_id} play={(target) => void player.play(target)}
      changed={async () => {
        await refresh()
        // 검수 결과는 콘텐츠 DB를 다시 읽어 반영합니다(모델 호출 없음).
        await analyze({ url: registered.video_url ?? '', content_id: registered.content_id, analysis_mode: 'precomputed' })
      }} />}

    <details className="g-dev">
      <summary>개발자 패널</summary>
      <dl>
        <div><dt>분석 방식</dt><dd><select aria-label="분석 방식" value={mode} disabled={loading} onChange={(event) => setOverride(event.target.value as AnalysisMode)}>
          {(Object.keys(modeLabels) as AnalysisMode[]).map((key) =>
            <option key={key} value={key} disabled={key === 'live' && !library?.live_available}>{modeLabels[key]}</option>)}
        </select></dd></div>
        <div><dt>서버 기본값</dt><dd>{library?.mode ?? '-'}</dd></div>
        <div><dt>데이터 출처</dt><dd>{analysis?.result_source ? sourceLabels[analysis.result_source] : '-'}{analysis?.dataset && ` · ${datasetLabels[analysis.dataset]}`}</dd></div>
        <div><dt>Gemini 호출</dt><dd>{metrics?.api_calls != null ? `${metrics.api_calls}회${metrics.cached ? ' (저장된 분석 사용)' : ''}${metrics.model ? ` · ${metrics.model}` : ''}` : '집계 없음'}</dd></div>
        <div><dt>처리 시간</dt><dd>{metrics ? `${metrics.latency_ms} ms${metrics.db_lookup_ms != null ? ` (DB 조회 ${metrics.db_lookup_ms} ms)` : ''}` : '-'}</dd></div>
        <div><dt>토큰(입력/출력)</dt><dd>{metrics?.input_tokens != null ? `${metrics.input_tokens} / ${metrics.output_tokens}` : '-'}</dd></div>
        <div><dt>추정 비용</dt><dd>{metrics?.estimated_cost_usd != null ? `$${metrics.estimated_cost_usd.toFixed(4)} (공식 단가 기준 추정)` : '-'}</dd></div>
        <div><dt>작업 상태</dt><dd>{analysis ? [analysis.status, analysis.pending_scenes && `검수 대기 ${analysis.pending_scenes}개`,
          metrics?.dropped && `지도에서 확인 못 해 제외 ${metrics.dropped}곳${metrics.dropped_names?.length ? `(${metrics.dropped_names.join(', ')})` : ''}`].filter(Boolean).join(' · ') : '-'}</dd></div>
      </dl>
    </details>
  </section>
}
