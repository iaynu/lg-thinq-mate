import { useEffect, useRef, type RefObject } from 'react'
import { AudioLines, Mic, Square } from 'lucide-react'
import { Core } from '../Core'
import { useVoice } from '../voice/useVoice'
import type { Phase } from '../voice/state'
import type { VoiceEndpoint } from '../voice/session'

const labels: Record<Phase, string> = {
  idle: '대기 중', connecting: '연결 중', reconnecting: '다시 연결 중', ready: '말씀해 주세요',
  listening: '듣고 있어요', processing: '답변을 준비하고 있어요', speaking: '답변 중', error: '연결 확인 필요',
}

export function TravelAssistant({ endpoint, connected, onActive, onTalking, onSpeechStart, onUserLine, speaker }: {
  endpoint: VoiceEndpoint; connected: boolean; onActive: (active: boolean) => void
  onTalking: (talking: boolean) => void; onSpeechStart: () => void; onUserLine: (text: string) => void
  speaker: RefObject<((text: string) => boolean) | null>
}) {
  const audio = useRef<HTMLAudioElement>(null)
  const feed = useRef<HTMLDivElement>(null)
  const voice = useVoice(audio, undefined, endpoint, '네, 길목 비서 자비스예요. 영상 속 장소나 귀가 시간을 물어보세요.', onSpeechStart)
  const { phase, notice, transcripts } = voice.state
  const { announce } = voice
  const active = phase !== 'idle' && phase !== 'error'
  // 듣거나 답하는 동안에는 영상 소리를 낮추도록 알립니다.
  const talking = phase === 'listening' || phase === 'processing' || phase === 'speaking'
  useEffect(() => {
    onActive(active)
    return () => onActive(false)
  }, [active, onActive])
  useEffect(() => {
    onTalking(talking)
    return () => onTalking(false)
  }, [talking, onTalking])
  // 대화 중에는 길목 화면 안내도 자비스의 목소리로 말합니다.
  useEffect(() => {
    speaker.current = active ? announce : null
    return () => { speaker.current = null }
  }, [active, announce, speaker])
  useEffect(() => {
    if (feed.current) feed.current.scrollTop = feed.current.scrollHeight
  }, [transcripts])
  // 인식이 끝난 사용자 발화를 한 번씩만 알립니다. 화면은 이 문장으로 장면 질문인지 판단합니다.
  const heard = useRef(new Set<string>())
  const userLine = useRef(onUserLine)
  userLine.current = onUserLine
  useEffect(() => {
    for (const line of transcripts) {
      if (line.role !== 'user' || !line.final || heard.current.has(line.id)) continue
      heard.current.add(line.id)
      userLine.current(line.text)
    }
  }, [transcripts])

  return <section className="g-card g-assistant" aria-label="길목 AI 비서">
    <div className="g-card-title"><AudioLines size={20} /><h2>길목 AI 비서 · 자비스</h2>
      <span role="status">{labels[phase]}</span>
    </div>
    <audio autoPlay ref={audio} />
    <div className="g-voice">
      <Core mode={phase} level={voice.level} spectrum={voice.spectrum} />
      <div className="g-voice-body">
        <p className="g-muted">“방금 분석한 장면 어디래?”, “저장한 장소 알려 줘”, “지금 집에 몇 시에 도착해?”</p>
        <div className="g-inline">
          {active ? <><button className="g-icon-btn" onClick={() => voice.stop()}><Square size={15} />대화 종료</button>
            {voice.microphoneActive && <button onClick={voice.toggleMute} aria-pressed={voice.muted}>{voice.muted ? '마이크 켜기' : '음소거'}</button>}
            {voice.playbackBlocked && <button onClick={voice.play}>음성 재생</button>}</> :
            <button className="g-primary g-icon-btn" disabled={!connected || !voice.backend?.api_key_configured} onClick={() => {
              window.speechSynthesis?.cancel()
              voice.start()
            }}>
              <Mic size={16} />자비스와 대화</button>}
        </div>
        {(notice || voice.backend === null || voice.backend?.api_key_configured === false) && <p className="g-message" role="status">
          {notice || (voice.backend === null ? '음성 서버 연결을 확인해 주세요.' : '서버에 OpenAI API 키가 필요해요.')}</p>}
      </div>
    </div>
    {transcripts.length > 0 && <div className="g-conversation" ref={feed} role="log" aria-label="자비스 음성 대화">
      {transcripts.map((line) => <div key={line.id} data-speaker={line.role}><span>{line.role === 'user' ? '나' : '자비스'}</span>
        <p>{line.text || '자막 생성 중…'}</p></div>)}
    </div>}
  </section>
}
