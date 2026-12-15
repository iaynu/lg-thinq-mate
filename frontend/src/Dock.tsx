import { useEffect, useState } from 'react'
import { AudioLines, Navigation } from 'lucide-react'

function pad(value: number) {
  return String(value).padStart(2, '0')
}

function Clock() {
  const [now, setNow] = useState(() => new Date())

  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(timer)
  }, [])

  return (
    <time className="car-clock" dateTime={now.toISOString()}>
      <b>{pad(now.getHours())}:{pad(now.getMinutes())}</b>
      <span>{now.toLocaleDateString('ko-KR', { month: 'long', day: 'numeric', weekday: 'short' })}</span>
    </time>
  )
}

/** 차량 디스플레이 하단의 앱 독. 음성 콘솔과 길목을 오갑니다. */
export function Dock({ current }: { current: 'voice' | 'gilmok' }) {
  return (
    <nav className="car-dock" aria-label="앱 전환">
      <Clock />
      <div className="car-apps">
        <a href="/" aria-current={current === 'voice' ? 'page' : undefined}><span><AudioLines size={24} /></span>자비스</a>
        <a href="/gilmok/" aria-current={current === 'gilmok' ? 'page' : undefined}><span><Navigation size={24} /></span>길목</a>
      </div>
      <span className="car-dock-end" aria-hidden="true" />
    </nav>
  )
}
