import { useEffect, useRef, useState } from 'react'

type EventRow = {
  event_id: string
  event_type: string
  priority: 'high' | 'normal' | 'low'
  source: string
  label: string
  status: string
  at: string
}
type Snapshot = { pending: number; next_event_id: string | null; history: EventRow[] }

const DEMOS = {
  nearby: { label: '저장 장소 접근', location: { lat: 37.7748, lng: 128.9449 } },
  destination: { label: '목적지 접근', location: { lat: 37.8033, lng: 128.9088 } },
  closed: {
    label: '장소 영업 종료',
    event: { event_type: 'PLACE_CLOSED', priority: 'normal', data: { place_id: 'place_002', place_name: '경포 호수 카페' } },
  },
  route: {
    label: '경로 변경',
    event: { event_type: 'ROUTE_CHANGED', priority: 'normal', data: { route_id: 'route_001', summary: '해안도로 정체를 피해 안목로로 우회합니다.' } },
  },
  message: {
    label: '새 메시지',
    event: { event_type: 'NEW_MESSAGE', priority: 'high', data: { message_id: 'demo_new_01', sender: '지민', summary: '도착하면 카페 입구에서 만나자.' } },
  },
  schedule: {
    label: '여행 일정 알림',
    event: { event_type: 'TRAVEL_SCHEDULE_REMINDER', priority: 'low', data: { item_id: 'demo_reminder_01', title: '경포해변 산책', starts_at: '' } },
  },
} as const

export type DemoEvent = keyof typeof DEMOS
export const demoChoices = Object.entries(DEMOS).map(([key, value]) => ({ key: key as DemoEvent, label: value.label }))
export const eventStatuses: Record<string, string> = {
  queued: '대기', sent: '음성 안내 생성', interrupted: '안내 중단', failed: '안내 실패',
  duplicate: '중복 제외', expired: '만료', full: '대기열 초과',
}

type ProactiveOptions = {
  canStart: boolean
  canSpeak: boolean
  start: () => void
  notify: (eventId: string) => Promise<boolean>
}

export function useProactive(channel: string, options: ProactiveOptions) {
  const [enabled, setEnabled] = useState(false)
  const [connected, setConnected] = useState(false)
  const [snapshot, setSnapshot] = useState<Snapshot>({ pending: 0, next_event_id: null, history: [] })
  const [sending, setSending] = useState(false)
  const [feedback, setFeedback] = useState<string | null>(null)
  const callbacks = useRef(options)
  const attempted = useRef<string | null>(null)
  const announced = useRef<string | null>(null)

  useEffect(() => { callbacks.current = options }, [options])

  useEffect(() => {
    if (!enabled) return
    const connection = new EventSource('/api/events/' + channel + '/stream')
    connection.onopen = () => setConnected(true)
    connection.onerror = () => setConnected(false)
    connection.onmessage = ({ data }) => {
      const next = JSON.parse(data) as Snapshot
      setSnapshot(next)
    }
    return () => {
      connection.close()
      setConnected(false)
    }
  }, [channel, enabled])

  const eventId = snapshot.next_event_id
  const { canStart, canSpeak } = options
  useEffect(() => {
    if (!enabled || !connected || !eventId) return
    if (canStart && attempted.current !== eventId) {
      attempted.current = eventId
      callbacks.current.start()
      return
    }
    if (!canSpeak || announced.current === eventId) return

    let disposed = false
    let timer: ReturnType<typeof setTimeout> | undefined
    async function deliver(id: string) {
      const accepted = await callbacks.current.notify(id).catch(() => false)
      if (accepted) {
        announced.current = id
      } else if (!disposed) {
        timer = setTimeout(() => void deliver(id), 650)
      }
    }

    void deliver(eventId)
    return () => {
      disposed = true
      clearTimeout(timer)
    }
  }, [canStart, canSpeak, connected, enabled, eventId])

  function toggle() {
    attempted.current = null
    setFeedback(null)
    setEnabled((current) => !current)
  }

  async function simulate(kind: DemoEvent) {
    const entry = DEMOS[kind]
    const route = '/api/events/' + channel
    setSending(true)
    setFeedback(null)
    try {
      let response: Response
      if ('location' in entry) {
        response = await fetch(route + '/location', {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(entry.location),
        })
      } else {
        const data: Record<string, string> = { ...entry.event.data }
        if ('starts_at' in data) data.starts_at = new Date(Date.now() + 10 * 60_000).toISOString()
        response = await fetch(route, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...entry.event, data, event_id: crypto.randomUUID(), source: 'demo' }),
        })
      }
      if (!response.ok) throw new Error('이벤트를 보낼 수 없습니다.')
      const result = await response.json()
      if (Array.isArray(result.submitted) && !result.submitted.length) {
        setFeedback('이미 이 지점 근처에 있어 새 위치 알림이 없습니다.')
      } else if (result.status && result.status !== 'queued') {
        setFeedback(eventStatuses[result.status] ?? '이벤트를 대기열에 추가하지 못했습니다.')
      }
    } catch {
      setFeedback('이벤트를 보낼 수 없습니다. FastAPI와 알림 연결 상태를 확인해 주세요.')
    } finally {
      setSending(false)
    }
  }

  return { enabled, connected, snapshot, sending, feedback, toggle, simulate }
}
