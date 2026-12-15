import { useEffect, useRef, useState } from 'react'
import { Check, EyeOff, Play, SkipForward, Trash2 } from 'lucide-react'
import type { SceneEdit, VideoPlace, VideoScene } from './api'
import { clockSeconds, clockText, editWindow } from './playback'

/** AI가 찾은 장면을 사용자가 고치는 칸. 영상을 다시 분석하지 않고 시간만 바꿉니다. */
export function SceneEditor({ place, scene, duration, busy, preview, browse, now, submit, close }: {
  place: VideoPlace; scene: VideoScene | undefined; duration: number | null; busy: boolean
  preview: (start: number, end: number) => void; browse: (at: number) => void; now: () => number | null
  submit: (edit: Omit<SceneEdit, 'candidate_id'>) => void; close: () => void
}) {
  const [start, setStart] = useState(clockText(scene?.start_sec ?? null))
  const [end, setEnd] = useState(clockText(scene?.end_sec ?? null))
  const [notice, setNotice] = useState('')
  const box = useRef<HTMLDivElement>(null)
  // 카드보다 위에 열리므로 영상과 편집 칸이 보이는 곳으로 화면을 옮깁니다.
  useEffect(() => { box.current?.scrollIntoView({ block: 'center', behavior: 'smooth' }) }, [])
  const from = clockSeconds(start)
  const to = clockSeconds(end)
  const problem = !start && !end ? '' : from == null || to == null ? '시간은 1:05처럼 적어 주세요.'
    : to - from < 3 || to - from > 20 ? '장면은 3초에서 20초 사이로 정해 주세요.'
      : duration != null && to > duration ? '끝 시간이 영상 길이를 넘어요.' : ''
  const ready = from != null && to != null && !problem

  function takeNow() {
    const time = now()
    if (time == null) { setNotice('먼저 영상에서 장면을 찾아 주세요.'); return }
    const window = editWindow(time, duration)
    setStart(clockText(window.start))
    setEnd(clockText(window.end))
    setNotice('')
  }

  return <div ref={box} className="g-scene-edit" role="group" aria-label={`${place.name} 장면 고치기`}>
    <div className="g-between"><strong>{place.name} · {scene ? '장면 고치기' : '장면 넣기'}</strong>
      <button type="button" className="g-quiet" onClick={close}>닫기</button></div>
    <p className="g-muted">영상을 넘겨 보며 이 장소가 나오는 곳을 찾은 뒤, 지금 시각을 넣거나 시간을 직접 적어 주세요.</p>
    <div className="g-inline">
      <button type="button" className="g-icon-btn g-quiet" onClick={() => browse(scene?.start_sec ?? 0)}><SkipForward size={14} />영상에서 찾기</button>
      <button type="button" className="g-quiet" onClick={takeNow}>지금 시각부터 15초</button>
    </div>
    <div className="g-scene-times">
      <label>시작<input value={start} onChange={(event) => setStart(event.target.value)} placeholder="1:05" inputMode="text" /></label>
      <label>끝<input value={end} onChange={(event) => setEnd(event.target.value)} placeholder="1:20" inputMode="text" /></label>
    </div>
    {(problem || notice) && <p className="g-amber" role="status">{problem || notice}</p>}
    <div className="g-inline">
      <button type="button" className="g-icon-btn g-quiet" disabled={!ready} onClick={() => { if (ready) preview(from, to) }}><Play size={14} />미리 보기</button>
      <button type="button" className="g-icon-btn g-primary" disabled={busy || !ready}
        onClick={() => { if (ready) submit({ op: 'fix', scene_id: scene?.scene_id, start_sec: from, end_sec: to }) }}><Check size={14} />저장</button>
    </div>
    <div className="g-inline">
      {scene && <button type="button" className="g-icon-btn g-quiet" disabled={busy} onClick={() => submit({ op: 'remove', scene_id: scene.scene_id })}><Trash2 size={14} />이 장면 빼기</button>}
      <button type="button" className="g-icon-btn g-quiet" disabled={busy} onClick={() => submit({ op: 'hide' })}><EyeOff size={14} />영상에 없는 곳이에요</button>
    </div>
  </div>
}
