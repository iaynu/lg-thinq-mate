import { useState } from 'react'
import { Check, Heart, ImageOff, Pencil, Play, Undo2 } from 'lucide-react'
import type { PlaceImage, VideoAnalysis, VideoPlace, VideoScene } from './api'
import { stamp } from './playback'

const imageLabels: Record<PlaceImage['kind'], string> = {
  video_frame: '영상 장면', reference_photo: '참고 사진', video_thumbnail: '영상 대표 이미지',
}
const evidenceLabels: Record<VideoPlace['source'], string> = {
  title: '영상 제목', description: '영상 설명·챕터', indexed_video: '공개 영상 정보', scene: '영상 장면',
  episode_index: '가자고 회차별 장소 정리', visual_inference: '풍경으로 추정', precomputed: '검수한 영상 장면', live_ai: 'AI가 읽은 근거',
}

/** 확인 수준. 사람이 검수한 장면과 AI가 방금 찾은 후보를 같은 말로 부르지 않습니다. */
function badge(place: VideoPlace, source: VideoAnalysis['result_source']): [string, string] | null {
  if (source === 'live_ai') {
    return place.verification_status === 'verified' ? ['verified', 'AI 추출 · 지도 일치']
      : place.verification_status === 'ambiguous' ? ['ambiguous', 'AI 추출 · 지점 선택 필요'] : ['candidate', 'AI 추출 · 미확인']
  }
  if (source === 'mock') return ['candidate', '시험용 데이터']
  return source === 'precomputed' ? ['verified', '장면 검수 완료'] : null
}

export function PlaceCandidateCard({ place, source, activeScene, playing, savedPlaceIds, savedMapUrls, saving, disabled, play, save, editing }: {
  place: VideoPlace; source: VideoAnalysis['result_source']; activeScene: string | null; playing: boolean
  savedPlaceIds: Set<string>; savedMapUrls: Set<string>; saving: boolean; disabled: boolean
  play: (scene: VideoScene) => void; save: (placeId?: string) => void
  /** AI가 찾은 결과일 때만 장면을 고칠 수 있습니다. */
  editing?: { open: boolean; toggle: (scene: VideoScene | undefined) => void; restore: () => void }
}) {
  const [broken, setBroken] = useState('')
  const [picked, setPicked] = useState('')
  const choices = place.choices ?? []
  const placeId = choices.length ? picked : place.place_id
  const saved = savedMapUrls.has(place.map_url) || Boolean(placeId && savedPlaceIds.has(placeId))
  const scenes = place.scenes ?? []
  const active = scenes.find((scene) => scene.scene_id === activeScene)
  const scene = active ?? scenes[0]
  const image = place.image && place.image.url !== broken ? place.image : null
  const status = badge(place, source)
  const blocked = place.verification_status === 'ambiguous' && !picked
  const picture = image
    ? <img src={image.url} alt="" loading="lazy" onError={() => setBroken(image.url)} />
    : <span className="g-place-noimage"><ImageOff size={22} />이미지 없음</span>

  return <li className="g-place" data-active={Boolean(active)}>
    {scene
      ? <button type="button" className="g-place-image" onClick={() => play(scene)} aria-label={`${place.name} 장면 ${stamp(scene.start_sec)}부터 재생`}>
        {picture}<span className="g-place-play"><Play size={18} /></span></button>
      : <div className="g-place-image">{picture}</div>}
    <div className="g-place-body">
      <small>{image ? `${imageLabels[image.kind]}${image.credit ? ` · ${image.credit}` : ''}` : '등록된 이미지가 없어요'}</small>
      <div className="g-between"><h3>{place.name}</h3><span className="g-muted">{place.category}</span></div>
      {status && <span className="g-badge" data-status={status[0]}>{status[1]}</span>}
      {choices.length > 0 ? <label className="g-place-choice">어느 지점인가요?<select value={picked} onChange={(event) => setPicked(event.target.value)}>
        <option value="">지점을 골라 주세요</option>
        {choices.map((row) => <option key={row.place_id} value={row.place_id}>{row.name} · {row.address}</option>)}
      </select></label> : <p>{place.address || `${place.area ? `${place.area} · ` : ''}주소는 지도에서 확인해 주세요`}
        {place.address && place.address_source && <> <a href={place.address_source} target="_blank" rel="noreferrer">{place.address_source_title}</a></>}</p>}
      {place.description && <p className="g-muted">{place.description}</p>}
      <p className="g-muted">{place.evidence_url
        ? <a href={place.evidence_url} target="_blank" rel="noreferrer">{scene?.edited ? 'YouTube에서 보기' : evidenceLabels[place.source]}</a> : evidenceLabels[place.source]}
        {!scene?.edited && ` · “${place.evidence}”`}</p>
      {scene && <p className="g-place-time">{stamp(scene.start_sec)}–{stamp(scene.end_sec)} · {Math.round(scene.duration_sec)}초
        {scene.edited ? ' · 직접 정한 장면' : scene.estimated ? ' · 언급된 시점' : `${source === 'live_ai' ? ' · AI가 찾은 장면' : ''}${!scene.short_clip ? '' : scene.visible_start_sec != null && scene.visible_end_sec != null
          ? ` · 장소는 ${stamp(scene.visible_start_sec)}–${stamp(scene.visible_end_sec)}에 보여요` : ' · 짧게 나오는 장면'}`}</p>}
      {scenes.length > 1 && <div className="g-inline" role="group" aria-label="이 장소의 다른 장면">{scenes.map((row) =>
        <button type="button" key={row.scene_id} className="g-quiet g-place-chip" aria-pressed={row.scene_id === activeScene}
          onClick={() => play(row)}>{stamp(row.start_sec)}</button>)}</div>}
      <div className="g-inline g-place-actions">
        {scene && <button type="button" className="g-icon-btn" onClick={() => play(scene)}><Play size={15} />{active && playing ? '처음부터' : '장면 재생'}</button>}
        <button type="button" className="g-icon-btn g-primary" disabled={disabled || saving || saved || blocked} onClick={() => save(picked || undefined)}>
          {saved ? <><Check size={15} />찜 완료</> : <><Heart size={15} />{saving ? '저장 중' : blocked ? '지점 선택 후 찜' : '찜하기'}</>}</button>
      </div>
      {!scene && place.edited && <p className="g-muted">장면을 뺐어요. 맞는 장면을 넣거나 되돌릴 수 있어요.</p>}
      {editing && <div className="g-inline">
        <button type="button" className="g-icon-btn g-quiet g-place-chip" disabled={disabled} aria-pressed={editing.open}
          onClick={() => editing.toggle(scene)}><Pencil size={13} />{scene ? '장면 고치기' : '장면 넣기'}</button>
        {place.edited && <button type="button" className="g-icon-btn g-quiet g-place-chip" disabled={disabled} onClick={editing.restore}><Undo2 size={13} />AI 결과로 되돌리기</button>}
      </div>}
      <a href={place.map_url} target="_blank" rel="noreferrer">지도 열기</a>
    </div>
  </li>
}
