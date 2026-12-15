import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  Activity, AudioLines, Bell, CircleAlert, Gauge, MessageSquareText,
  Mic, MicOff, Power, Radio, RotateCw, Square, Terminal, Volume2,
} from 'lucide-react'
import { Core, type CoreMode } from './Core'
import { Dock } from './Dock'
import { useVoice } from './voice/useVoice'
import { useWakeWord } from './voice/useWakeWord'
import { demoChoices, eventStatuses, useProactive, type DemoEvent } from './voice/useProactive'
import { estimateUsd, latencySummary } from './voice/metrics'
import type { Phase } from './voice/state'

const phaseLabels: Record<Phase, { label: string; hint: string }> = {
  idle: { label: '대기 중', hint: '세션을 시작하면 마이크로 대화할 수 있습니다.' },
  connecting: { label: '연결 중', hint: '브라우저에 마이크 권한 요청이 표시되면 허용해 주세요.' },
  reconnecting: { label: '재연결 중', hint: '새 음성 세션에 연결하고 있습니다.' },
  ready: { label: '청취 대기', hint: '마이크에 대고 한국어로 말씀해 주세요.' },
  listening: { label: '듣고 있어요', hint: '발화가 끝나면 자비스가 응답합니다.' },
  processing: { label: '응답 준비 중', hint: '자비스가 답변을 준비하고 있습니다.' },
  speaking: { label: '자비스가 말하는 중', hint: '대화 중 언제든 말씀하실 수 있습니다.' },
  error: { label: '연결 오류', hint: '연결 기록을 확인한 뒤 세션을 다시 시작해 주세요.' },
}

const modeCodes: Record<CoreMode, string> = {
  idle: 'OFFLINE',
  armed: 'WAKE ARMED',
  connecting: 'LINKING',
  reconnecting: 'RELINKING',
  ready: 'STANDBY',
  listening: 'LISTENING',
  processing: 'PROCESSING',
  speaking: 'SPEAKING',
  error: 'FAULT',
}

const priorityLabels = { high: '높음', normal: '보통', low: '낮음' }

function settingLabel(value: boolean | undefined) {
  if (value === undefined) return '상태 미확인'
  return value ? '켜짐' : '꺼짐'
}

function pad(value: number) {
  return String(value).padStart(2, '0')
}

function Elapsed({ since }: { since: number | null }) {
  const [, tick] = useState(0)

  useEffect(() => {
    if (since === null) return
    const timer = setInterval(() => tick((count) => count + 1), 1000)
    return () => clearInterval(timer)
  }, [since])

  if (since === null) return <>—</>
  const seconds = Math.max(0, Math.floor((Date.now() - since) / 1000))
  return <>{pad(Math.floor(seconds / 60))}:{pad(seconds % 60)}</>
}

function Dot({ on }: { on: boolean }) {
  return <span className="hud-dot" data-on={on} />
}

function Panel({ id, code, title, icon, aside, className, children }: {
  id: string
  code: string
  title: string
  icon: ReactNode
  aside?: ReactNode
  className?: string
  children: ReactNode
}) {
  return (
    <section className={'hud-panel' + (className ? ' ' + className : '')} aria-labelledby={id}>
      <header className="hud-panel-head">
        <h2 id={id}>{icon}{title}</h2>
        {aside}
        <span className="hud-code" aria-hidden="true">{code}</span>
      </header>
      {children}
    </section>
  )
}

export function App() {
  const audio = useRef<HTMLAudioElement>(null)
  const transcriptFeed = useRef<HTMLDivElement>(null)
  const [eventChannel] = useState(() => crypto.randomUUID?.() ?? '')
  const [demoEvent, setDemoEvent] = useState<DemoEvent>('nearby')
  const [since, setSince] = useState<number | null>(null)
  const session = useVoice(audio, eventChannel, undefined, '네, 자비스입니다. 무엇을 도와드릴까요?')
  const { phase, transcripts, logs, latencyMs, notice, usage } = session.state
  const connected = ['ready', 'listening', 'processing', 'speaking'].includes(phase)
  const inSession = connected || phase === 'connecting' || phase === 'reconnecting'
  const health = session.backend
  const teamMode = health?.agent_mode === 'live'
  const latency = latencySummary(session.state.latencySamples)
  const estimatedCost = estimateUsd(usage, health?.model)
  const proactive = useProactive(eventChannel, {
    canStart: !inSession && Boolean(health?.api_key_configured),
    canSpeak: phase === 'ready' && session.agentConnected && !session.confirmation,
    start: session.startQuietly,
    notify: session.notify,
  })
  const wakeAvailable = Boolean(health?.wake_available && health.api_key_configured)
  const wake = useWakeWord(wakeAvailable, inSession, session.startFromWake)
  const wakeWord = health?.wake_word || '자비스'
  const status = !inSession && wake.phase === 'armed'
    ? { label: '호출어 대기 중', hint: '“' + wakeWord + '”라고 부르면 음성 세션을 시작합니다.' }
    : !inSession && wake.phase === 'arming'
      ? { label: '호출어 준비 중', hint: '마이크와 로컬 한국어 모델을 연결하고 있습니다.' }
      : phaseLabels[phase]
  const mode: CoreMode = !inSession && wake.phase === 'armed' ? 'armed' : phase
  const microphoneActive = session.microphoneActive || (!inSession && wake.settings !== null)
  const inputSettings = inSession ? session.microphoneSettings : wake.settings
  const microphoneLabel = microphoneActive
    ? (inSession ? '마이크 켜짐' : '마이크 · 로컬 감지')
    : session.muted ? '마이크 음소거' : '마이크 꺼짐'
  const linkLabel = connected ? '연결됨' : inSession ? '연결 중' : '연결 대기'
  const wakeLabel = wake.phase === 'armed'
    ? '“' + wakeWord + '” 대기 중'
    : wake.phase === 'arming'
      ? '준비 중'
      : wake.enabled && inSession
        ? '세션 중 일시 중지'
        : health === undefined
          ? '확인 중'
          : !wakeAvailable || !wake.supported ? '사용 불가' : '꺼짐'
  const wakeNotice = health?.api_key_configured && !wakeAvailable
    ? '로컬 한국어 모델을 설치하면 호출어를 사용할 수 있습니다.'
    : wakeAvailable && !wake.supported
      ? '이 브라우저에서는 로컬 주소와 AudioWorklet 지원이 필요합니다.'
      : null

  useEffect(() => {
    const feed = transcriptFeed.current
    if (feed) feed.scrollTop = feed.scrollHeight
  }, [transcripts])

  useEffect(() => {
    if (!inSession) setSince(null)
    else if (connected) setSince((current) => current ?? Date.now())
  }, [connected, inSession])

  const setupMessage = health === null
    ? 'FastAPI 서버를 실행한 뒤 연결 상태를 다시 확인해 주세요.'
    : health?.api_key_configured === false
      ? '.env에 OPENAI_API_KEY를 설정한 뒤 FastAPI를 다시 실행해 주세요.'
      : null
  const message = notice || setupMessage || wake.error || wakeNotice

  return (
    <div className="hud" data-mode={mode}>
      <header className="hud-top">
        <div className="hud-brand">
          <span className="hud-emblem" aria-hidden="true" />
          <div><strong>JARVIS</strong><span>VOICE INTERFACE</span></div>
        </div>
        <div className="hud-nav">
          <span className="hud-link">{microphoneActive ? <Mic size={15} /> : <MicOff size={15} />}{microphoneLabel}</span>
          <span className="hud-link"><Dot on={connected} />음성 링크 · {linkLabel}</span>
        </div>
      </header>

      <main className="hud-main">
        <section className="hud-core" aria-labelledby="voice-title">
          <h1 id="voice-title" className="hud-sr">자비스 음성 콘솔</h1>
          <audio ref={audio} autoPlay />
          <Core mode={mode} level={session.level} spectrum={session.spectrum} />
          <div className="hud-status" role="status">
            <span className="hud-mode" aria-hidden="true">{modeCodes[mode]}</span>
            <strong>{status.label}</strong>
            <span>{connected && session.muted ? '음소거를 해제하면 다시 말씀하실 수 있습니다.' : status.hint}</span>
          </div>
          <div className="hud-actions">
            {!inSession
              ? <button className="hud-btn primary" onClick={session.start} disabled={!health?.api_key_configured}>
                  <Power size={18} /> {phase === 'error' ? '다시 연결' : '음성 세션 시작'}
                </button>
              : <>
                  {connected && <button className="hud-btn" onClick={session.toggleMute} aria-pressed={session.muted}>
                    {session.muted ? <Mic size={16} /> : <MicOff size={16} />}
                    {session.muted ? '음소거 해제' : '마이크 음소거'}
                  </button>}
                  <button className="hud-btn danger" onClick={session.stop}>
                    <Square size={14} /> {connected ? '세션 종료' : '연결 취소'}
                  </button>
                </>}
            {session.playbackBlocked && inSession &&
              <button className="hud-btn" onClick={session.play}><Volume2 size={16} /> 음성 재생 허용</button>}
            <button
              className="hud-btn"
              aria-pressed={wake.enabled}
              disabled={!wake.enabled && (!wakeAvailable || !wake.supported)}
              onClick={wake.toggle}
            >
              <Radio size={16} /> {wake.enabled ? '호출어 끄기' : '호출어 켜기'}
            </button>
          </div>
          {message &&
            <p className="hud-notice" role={phase === 'error' ? 'alert' : 'status'}>
              <CircleAlert size={15} /><span>{message}</span>
            </p>}
          {session.confirmation &&
            <p className="hud-notice warn" role="status">
              <CircleAlert size={15} /><span>승인 대기 · {session.confirmation}. 적용하려면 “네, 진행해 주세요”라고 말해 주세요.</span>
            </p>}
        </section>

        <div className="hud-col hud-left">
          <Panel id="system-title" code="SYS·01" title="시스템 상태" icon={<Activity size={16} />}
            aside={
              <button className="hud-icon-btn" title="서버 상태 다시 확인" aria-label="서버 상태 다시 확인"
                onClick={() => void session.refresh()} disabled={health === undefined}>
                <RotateCw size={14} />
              </button>
            }>
            <dl className="hud-rows">
              <div><dt>FastAPI</dt><dd><Dot on={Boolean(health)} />{health === undefined ? '확인 중' : health ? '응답 중' : '연결 안 됨'}</dd></div>
              <div><dt>Realtime 모델</dt><dd className="hud-data">{health?.model ?? '—'}</dd></div>
              <div><dt>음성 링크</dt><dd><Dot on={connected} />WebRTC · {linkLabel}</dd></div>
              <div><dt>여행 Agent</dt><dd>{!inSession ? '—' : session.agentConnected ? (teamMode ? '팀 도구 모드' : '모의 도구 연결됨') : '연결 대기'}</dd></div>
              <div><dt>호출어</dt><dd>{wakeLabel}</dd></div>
              <div>
                <dt>마이크 처리</dt>
                {inputSettings
                  ? <dd className="hud-chips">
                      <span data-active={inputSettings.noiseSuppression === true} title={'소음 억제 · ' + settingLabel(inputSettings.noiseSuppression)}>소음 억제</span>
                      <span data-active={inputSettings.echoCancellation === true} title={'에코 제거 · ' + settingLabel(inputSettings.echoCancellation)}>에코 제거</span>
                      <span data-active={inputSettings.autoGainControl === true} title={'자동 게인 · ' + settingLabel(inputSettings.autoGainControl)}>자동 게인</span>
                    </dd>
                  : <dd>—</dd>}
              </div>
            </dl>
          </Panel>

          <Panel id="telemetry-title" code="TEL·02" title="응답 성능" icon={<Gauge size={16} />}>
            <dl className="hud-readouts">
              <div>
                <dt title="발화 종료 이벤트에서 첫 음성 버퍼 시작 이벤트까지">첫 음성 스트림 지연</dt>
                <dd>{latencyMs ?? '—'}{latencyMs !== null && <small>ms</small>}</dd>
              </div>
              <div>
                <dt>세션 시간</dt>
                <dd><Elapsed since={since} /></dd>
              </div>
              <div>
                <dt>평균{latency ? ' · ' + latency.count + '회' : ''}</dt>
                <dd>{latency?.average ?? '—'}{latency && <small>ms</small>}</dd>
              </div>
              <div>
                <dt>P50 / P95</dt>
                <dd>{latency ? latency.p50 + ' / ' + latency.p95 : '—'}{latency && <small>ms</small>}</dd>
              </div>
              <div>
                <dt>입력 / 출력 토큰</dt>
                <dd>{usage.input > 0 || usage.output > 0 ? usage.input + ' / ' + usage.output : '—'}</dd>
              </div>
              <div>
                <dt>추정 Realtime 비용</dt>
                <dd>{estimatedCost === null ? '—' : '$' + estimatedCost.toFixed(5)}</dd>
              </div>
            </dl>
          </Panel>

          <Panel id="events-title" code="EVT·03" title="능동 알림" icon={<Bell size={16} />} className="hud-fill"
            aside={
              <span className="hud-link">
                <Dot on={proactive.connected} />
                {proactive.connected ? '대기 ' + proactive.snapshot.pending + '건' : proactive.enabled ? '연결 중' : '꺼짐'}
              </span>
            }>
            <div className="hud-scroll">
              <div className="hud-event-controls">
                <button className="hud-btn" aria-pressed={proactive.enabled}
                  disabled={!proactive.enabled && (!eventChannel || !health?.api_key_configured)} onClick={proactive.toggle}>
                  <Bell size={16} /> {proactive.enabled ? '능동 알림 끄기' : '능동 알림 켜기'}
                </button>
                {teamMode ? <p className="hud-feedback">팀 모드에서는 외부 이벤트 API로 알림을 받습니다.</p> : <>
                  <label htmlFor="demo-event">모의 이벤트</label>
                  <select id="demo-event" value={demoEvent} onChange={(event) => setDemoEvent(event.target.value as DemoEvent)}
                    disabled={!proactive.connected || proactive.sending}>
                    {demoChoices.map(({ key, label }) => <option key={key} value={key}>{label}</option>)}
                  </select>
                  <button className="hud-btn" onClick={() => void proactive.simulate(demoEvent)}
                    disabled={!proactive.connected || proactive.sending}>이벤트 보내기</button>
                </>}
              </div>
              {proactive.feedback && <p className="hud-feedback" role="status">{proactive.feedback}</p>}
              <div className="hud-history">
                {proactive.snapshot.history.map((entry, index) => (
                  <div className="hud-event-row" key={entry.event_id + entry.at + index}>
                    <span className="hud-event-label">{entry.label}</span>
                    <span data-priority={entry.priority}>{priorityLabels[entry.priority] ?? '보통'}</span>
                    <span>{eventStatuses[entry.status] ?? entry.status}</span>
                  </div>
                ))}
              </div>
            </div>
          </Panel>
        </div>

        <div className="hud-col hud-right">
          <Panel id="transcript-title" code="COM·04" title="실시간 자막" icon={<MessageSquareText size={16} />} className="hud-fill hud-wide">
            <div className="hud-scroll hud-feed" ref={transcriptFeed} role="log" aria-label="대화 자막">
              {transcripts.length === 0
                ? <div className="hud-empty">
                    <MessageSquareText size={26} />
                    <strong>아직 대화가 없습니다</strong>
                    <span>대화를 시작하면 이곳에 자막이 표시됩니다.</span>
                  </div>
                : transcripts.map((line) =>
                    <article className={'hud-line ' + line.role} data-live={!line.final} key={line.id}>
                      <div className="hud-speaker">{line.role === 'user' ? <Mic size={13} /> : <AudioLines size={13} />}
                        {line.role === 'user' ? '나' : '자비스'}
                      </div>
                      <p>{line.text || '자막 생성 중…'}</p>
                    </article>,
                  )}
            </div>
          </Panel>

          <Panel id="log-title" code="LOG·05" title="연결·도구 기록" icon={<Terminal size={16} />} className="hud-fill">
            <div className="hud-scroll hud-log" aria-live="polite">
              {logs.length
                ? [...logs].reverse().map((log) =>
                    <div className={'hud-log-item ' + log.level} key={log.id}><time>{log.time}</time><span>{log.text}</span></div>)
                : <p className="hud-log-empty">세션 연결과 종료 기록이 여기에 표시됩니다.</p>}
            </div>
          </Panel>
        </div>
      </main>
      <Dock current="voice" />
    </div>
  )
}
