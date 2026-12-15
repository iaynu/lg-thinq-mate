import { useCallback, useEffect, useState } from 'react'
import { Check, Play, X } from 'lucide-react'
import { call, type ReviewPlace, type ReviewScene, type ReviewStatus } from './api'
import { clockSeconds, clockText } from './playback'
import type { Clip } from './useClipPlayer'

const labels: Record<ReviewStatus, string> = { pending: '검수 대기', verified: '검수 완료', rejected: '사용 안 함', not_found: '못 찾음' }
const tones: Record<ReviewStatus, string> = { pending: 'candidate', verified: 'verified', rejected: 'error', not_found: 'unknown' }
const confidence: Record<string, string> = { high: '높음', medium: '보통', low: '낮음' }

function SceneRow({ place, scene, videoId, play, done }: {
  place: ReviewPlace; scene: ReviewScene; videoId: string; play: (clip: Clip) => void; done: () => Promise<void>
}) {
  const [start, setStart] = useState(clockText(scene.start_sec))
  const [end, setEnd] = useState(clockText(scene.end_sec))
  const [thumbnail, setThumbnail] = useState(clockText(scene.thumbnail_sec))
  const [seen, setSeen] = useState(scene.status === 'verified')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const from = clockSeconds(start)
  const to = clockSeconds(end)
  const at = clockSeconds(thumbnail)
  const timed = from != null && to != null && to > from

  async function finish(status: ReviewStatus) {
    setBusy(true)
    setNotice('')
    try {
      await call('/api/video/review', { body: { scene_id: scene.scene_id, status, start_sec: from, end_sec: to, thumbnail_sec: at } })
      await done()
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '검수 결과를 저장하지 못했어요.')
    } finally { setBusy(false) }
  }

  return <li>
    <div className="g-between"><h3>{place.place_name}</h3><span className="g-badge" data-status={tones[scene.status]}>{labels[scene.status]}</span></div>
    <p className="g-muted">{scene.visual_evidence || '화면에서 찾은 근거가 없어요.'}{scene.confidence_level && ` (AI 확신 ${confidence[scene.confidence_level] ?? scene.confidence_level})`}</p>
    <div className="g-review-times">
      <label>시작<input value={start} onChange={(event) => setStart(event.target.value)} placeholder="1:05" /></label>
      <label>종료<input value={end} onChange={(event) => setEnd(event.target.value)} placeholder="1:20" /></label>
      <label>대표 이미지<input value={thumbnail} onChange={(event) => setThumbnail(event.target.value)} placeholder="1:12" /></label>
    </div>
    <label className="g-check"><input type="checkbox" checked={seen} onChange={(event) => setSeen(event.target.checked)} />이 구간에 이 장소가 실제로 보여요</label>
    <div className="g-inline">
      <button type="button" className="g-icon-btn" disabled={!timed} onClick={() => {
        if (timed) play({ key: `review-${scene.scene_id}`, videoId, name: `${place.place_name} 검수`, start: from, end: to, file: null })
      }}><Play size={15} />구간 재생</button>
      <button type="button" className="g-icon-btn g-primary" disabled={busy || !seen || !timed || at == null} onClick={() => void finish('verified')}><Check size={15} />검수 완료</button>
      <button type="button" className="g-icon-btn g-quiet" disabled={busy} onClick={() => void finish('rejected')}><X size={15} />사용 안 함</button>
    </div>
    {notice && <p className="g-message" role="alert">{notice}</p>}
  </li>
}

/** AI가 찾은 구간을 사람이 보고 고치는 화면. 검수를 마친 장면만 장소 후보로 나옵니다. */
export function SceneReview({ videoId, play, changed }: { videoId: string; play: (clip: Clip) => void; changed: () => Promise<void> }) {
  const [places, setPlaces] = useState<ReviewPlace[] | null>(null)
  const [error, setError] = useState('')
  const load = useCallback(async () => {
    try {
      setPlaces((await call<{ places: ReviewPlace[] }>(`/api/content/${videoId}/places?include=all`)).places)
      setError('')
    } catch (failure) { setError(failure instanceof Error ? failure.message : '검수할 장면을 불러오지 못했어요.') }
  }, [videoId])
  useEffect(() => { void load() }, [load])

  const rows = places?.flatMap((place) => place.scenes.map((scene) => ({ place, scene }))) ?? []
  const waiting = rows.filter(({ scene }) => scene.status === 'pending').length
  if (error) return <p className="g-message" role="alert">{error}</p>
  if (!rows.length) return null
  return <details className="g-dev g-review">
    <summary>장면 검수 · {waiting ? `대기 ${waiting}개` : '대기 없음'}</summary>
    <p className="g-muted">AI가 찾은 구간이에요. 재생해 보고 시간을 고친 뒤 검수를 마쳐 주세요. 구간은 20초까지 정할 수 있어요.</p>
    <ul className="g-video-results">{rows.map(({ place, scene }) =>
      <SceneRow key={[scene.scene_id, scene.status, scene.start_sec, scene.end_sec].join('-')} place={place} scene={scene} videoId={videoId} play={play}
        done={async () => { await load(); await changed() }} />)}</ul>
  </details>
}
