import { useEffect, useRef } from 'react'
import type { Phase } from './voice/state'

export type CoreMode = Phase | 'armed'
type Rgb = [number, number, number]
type Memory = {
  tone: Rgb
  speed: number
  glow: number
  sweep: number
  spin: number
  input: number
  output: number
  bars: Float32Array
  bins: Uint8Array<ArrayBuffer>
  last: number
}

const LOOK: Record<CoreMode, { tone: Rgb; speed: number; glow: number }> = {
  idle: { tone: [88, 178, 214], speed: 0.35, glow: 0.64 },
  armed: { tone: [94, 220, 255], speed: 0.55, glow: 0.7 },
  connecting: { tone: [94, 220, 255], speed: 2.6, glow: 0.8 },
  reconnecting: { tone: [255, 182, 72], speed: 2.6, glow: 0.8 },
  ready: { tone: [94, 220, 255], speed: 0.9, glow: 0.9 },
  listening: { tone: [110, 232, 255], speed: 1.2, glow: 1 },
  processing: { tone: [255, 182, 72], speed: 2.4, glow: 0.95 },
  speaking: { tone: [190, 244, 255], speed: 1.1, glow: 1.1 },
  error: { tone: [255, 93, 115], speed: 0.15, glow: 0.6 },
}

const TAU = Math.PI * 2
const BARS = 120
const BINS = 32
const GAUGE = 14
// 블록 링의 점등/소등 구간 길이. 합계는 60칸입니다.
const RUNS = [9, 3, 14, 2, 6, 4, 11, 3, 5, 3]

function paint(ctx: CanvasRenderingContext2D, element: HTMLCanvasElement, m: Memory, voice: number, t: number) {
  const width = element.clientWidth
  if (!width) return
  const ratio = Math.min(window.devicePixelRatio || 1, 2)
  const size = Math.round(width * ratio)
  if (element.width !== size) {
    element.width = size
    element.height = size
  }

  const R = size * 0.42
  const u = size / 560
  const glow = m.glow
  const [red, green, blue] = m.tone
  const ink = (alpha: number) => `rgba(${red | 0},${green | 0},${blue | 0},${Math.max(0, Math.min(1, alpha))})`
  const ring = (radius: number, from = 0, to = TAU, reverse = false) => {
    ctx.beginPath()
    ctx.arc(0, 0, radius, from, to, reverse)
    ctx.stroke()
  }

  ctx.setTransform(1, 0, 0, 1, 0, 0)
  ctx.clearRect(0, 0, size, size)
  ctx.translate(size / 2, size / 2)
  ctx.globalCompositeOperation = 'lighter'

  const halo = ctx.createRadialGradient(0, 0, R * 0.1, 0, 0, R * 1.15)
  halo.addColorStop(0, ink(0.24 * glow))
  halo.addColorStop(0.55, ink(0.06 * glow))
  halo.addColorStop(1, ink(0))
  ctx.fillStyle = halo
  ctx.beginPath()
  ctx.arc(0, 0, R * 1.15, 0, TAU)
  ctx.fill()

  // 바깥 눈금 링
  ctx.save()
  ctx.rotate(m.spin * 0.04)
  for (const major of [false, true]) {
    ctx.beginPath()
    for (let i = 0; i < 180; i++) {
      if ((i % 15 === 0) !== major) continue
      const angle = (i / 180) * TAU
      const cos = Math.cos(angle)
      const sin = Math.sin(angle)
      const inner = R * (major ? 0.945 : 0.975)
      ctx.moveTo(cos * inner, sin * inner)
      ctx.lineTo(cos * R, sin * R)
    }
    ctx.lineWidth = (major ? 1.8 : 1) * u
    ctx.strokeStyle = ink((major ? 0.8 : 0.3) * glow)
    ctx.stroke()
  }
  ctx.restore()

  // 3분할 회전 아크
  ctx.save()
  ctx.rotate(m.spin * 0.22)
  for (let i = 0; i < 3; i++) {
    const start = (i * TAU) / 3
    ctx.lineWidth = 9 * u
    ctx.strokeStyle = ink(0.1 * glow)
    ring(R * 0.9, start, start + TAU * 0.26)
    ctx.lineWidth = 2.4 * u
    ctx.strokeStyle = ink(0.9 * glow)
    ring(R * 0.9, start, start + TAU * 0.26)
    ctx.lineWidth = 6 * u
    ring(R * 0.9, start + TAU * 0.285, start + TAU * 0.297)
  }
  ctx.restore()

  // 역회전 블록 링
  ctx.save()
  ctx.rotate(-m.spin * 0.1)
  ctx.lineWidth = R * 0.045
  const step = TAU / 60
  let index = 0
  RUNS.forEach((run, n) => {
    ctx.strokeStyle = ink((n % 2 ? 0.09 : 0.4) * glow)
    ctx.beginPath()
    for (let i = 0; i < run; i++, index++) {
      const angle = index * step
      ctx.moveTo(Math.cos(angle) * R * 0.8, Math.sin(angle) * R * 0.8)
      ctx.arc(0, 0, R * 0.8, angle, angle + step * 0.76)
    }
    ctx.stroke()
  })
  ctx.restore()

  ctx.lineWidth = u
  ctx.strokeStyle = ink(0.24 * glow)
  ring(R * 0.745)

  // 방사형 음성 스펙트럼
  for (const echo of [false, true]) {
    ctx.beginPath()
    for (let k = 0; k < BARS; k++) {
      const angle = -Math.PI / 2 + ((k + 0.5) / BARS) * TAU
      const cos = Math.cos(angle)
      const sin = Math.sin(angle)
      const value = Math.min(1, m.bars[k])
      const from = R * (echo ? 0.485 : 0.5)
      const to = echo ? from - R * value * 0.07 : from + R * (0.012 + value * 0.2)
      ctx.moveTo(cos * from, sin * from)
      ctx.lineTo(cos * to, sin * to)
    }
    ctx.lineWidth = (echo ? 1.2 : 2.3) * u
    ctx.strokeStyle = ink((echo ? 0.4 : 0.95) * glow)
    ctx.stroke()
  }

  ctx.lineWidth = 1.2 * u
  ctx.strokeStyle = ink(0.5 * glow)
  ring(R * 0.47)

  ctx.save()
  ctx.rotate(m.spin * 0.7)
  ctx.setLineDash([R * 0.035, R * 0.025])
  ctx.strokeStyle = ink(0.42 * glow)
  ring(R * 0.42)
  ctx.restore()

  // 연결·응답 준비 중 스윕
  if (m.sweep > 0.01) {
    ctx.save()
    ctx.rotate(m.spin * 1.5)
    ctx.lineWidth = 3.4 * u
    for (let i = 0; i < 36; i++) {
      ctx.strokeStyle = ink((1 - i / 36) ** 2 * m.sweep)
      ring(R * 0.47, -i * 0.07, -(i + 1) * 0.07 - 0.004, true)
    }
    ctx.restore()
  }

  // 원형 오실로스코프
  const amplitude = R * (0.006 + voice * 0.07)
  ctx.beginPath()
  for (let i = 0; i < 180; i++) {
    const angle = (i / 180) * TAU
    const wave = Math.sin(angle * 3 + t * 2.1) + 0.6 * Math.sin(angle * 7 - t * 3.3) + 0.4 * Math.sin(angle * 12 + t * 5.2)
    const radius = R * 0.33 + wave * amplitude
    ctx.lineTo(Math.cos(angle) * radius, Math.sin(angle) * radius)
  }
  ctx.closePath()
  ctx.lineWidth = 7 * u
  ctx.strokeStyle = ink(0.1 * glow)
  ctx.stroke()
  ctx.lineWidth = 1.6 * u
  ctx.strokeStyle = ink(0.9 * glow)
  ctx.stroke()

  // 코어
  const coreRadius = R * (0.24 + voice * 0.08 + (0.5 + 0.5 * Math.sin(t * 1.6)) * 0.012)
  const core = ctx.createRadialGradient(0, 0, 0, 0, 0, coreRadius)
  core.addColorStop(0, `rgba(240,252,255,${Math.min(1, 0.95 * glow)})`)
  core.addColorStop(0.2, ink(0.85 * glow))
  core.addColorStop(0.6, ink(0.22 * glow))
  core.addColorStop(1, ink(0))
  ctx.fillStyle = core
  ctx.beginPath()
  ctx.arc(0, 0, coreRadius, 0, TAU)
  ctx.fill()

  ctx.lineWidth = 1.4 * u
  ctx.strokeStyle = ink(0.7 * glow)
  ring(R * 0.2)
  ctx.save()
  ctx.rotate(-m.spin * 0.9)
  ctx.lineWidth = 2.6 * u
  for (let i = 0; i < 3; i++) ring(R * 0.265, (i * TAU) / 3, (i * TAU) / 3 + TAU * 0.14)
  ctx.restore()

  // 고정 프레임: 상하 기준선과 입출력 레벨 게이지
  ctx.lineWidth = 1.2 * u
  ctx.strokeStyle = ink(0.6)
  ctx.beginPath()
  ctx.moveTo(0, -R * 1.04)
  ctx.lineTo(0, -R * 1.14)
  ctx.moveTo(0, R * 1.04)
  ctx.lineTo(0, R * 1.14)
  ctx.stroke()

  const span = Math.PI / 3 / GAUGE
  ctx.lineWidth = 4 * u
  for (const output of [false, true]) {
    const lit = Math.round(Math.min(1, output ? m.output : m.input) * GAUGE)
    for (let i = 0; i < GAUGE; i++) {
      const from = output ? Math.PI / 6 - i * span : (Math.PI * 5) / 6 + i * span
      ctx.strokeStyle = ink(i < lit ? 0.95 : 0.16)
      ring(R * 1.09, from, output ? from - span * 0.7 : from + span * 0.7, output)
    }
  }
  ctx.font = `600 ${Math.round(Math.max(10 * u, 8.5 * ratio))}px "JetBrains Mono", monospace`
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.fillStyle = ink(0.75)
  ctx.fillText('IN', Math.cos(Math.PI * 0.79) * R * 1.09, Math.sin(Math.PI * 0.79) * R * 1.09)
  ctx.fillText('OUT', Math.cos(Math.PI * 0.21) * R * 1.09, Math.sin(Math.PI * 0.21) * R * 1.09)
}

export function Core({ mode, level, spectrum }: {
  mode: CoreMode
  level: (output: boolean) => number
  spectrum: (output: boolean, bins: Uint8Array<ArrayBuffer>) => boolean
}) {
  const canvas = useRef<HTMLCanvasElement>(null)
  const memory = useRef<Memory | null>(null)

  useEffect(() => {
    const element = canvas.current
    const ctx = element?.getContext('2d')
    if (!element || !ctx) return
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
    const look = LOOK[mode]
    const m = memory.current ??= {
      tone: [look.tone[0], look.tone[1], look.tone[2]], speed: look.speed, glow: look.glow, sweep: 0, spin: 0, input: 0, output: 0,
      bars: new Float32Array(BARS), bins: new Uint8Array(BINS), last: 0,
    }
    const busy = mode === 'connecting' || mode === 'reconnecting' || mode === 'processing'
    const source = mode === 'speaking' ? true : mode === 'ready' || mode === 'listening' ? false : null
    let frame = 0
    m.last = 0

    function render(now: number) {
      if (!element || !ctx) return
      const still = reducedMotion.matches
      const dt = m.last ? Math.min(0.05, (now - m.last) / 1000) : 0
      m.last = now
      const ease = still ? 1 : 1 - Math.exp(-dt * 6)
      for (let i = 0; i < 3; i++) m.tone[i] += (look.tone[i] - m.tone[i]) * ease
      m.speed += (look.speed - m.speed) * ease
      m.glow += (look.glow - m.glow) * ease
      m.sweep += ((busy && !still ? 1 : 0) - m.sweep) * ease
      m.spin += dt * m.speed
      const t = still ? 0 : now / 1000

      const input = still ? 0 : level(false)
      const output = still ? 0 : level(true)
      m.input += (input - m.input) * (input > m.input ? 0.5 : 0.12)
      m.output += (output - m.output) * (output > m.output ? 0.5 : 0.12)
      const voice = source === null ? 0 : source ? m.output : m.input

      const heard = !still && source !== null && spectrum(source, m.bins)
      for (let k = 0; k < BARS; k++) {
        let target: number
        if (heard) {
          const quarter = k % 60
          const bin = 1 + Math.floor(((quarter < 30 ? quarter : 59 - quarter) / 30) * (BINS - 2))
          target = (m.bins[bin] / 255) ** 1.5 + voice * 0.12
        } else if (busy && !still) {
          target = 0.1 + 0.36 * Math.max(0, Math.sin((k / BARS) * TAU * 3 - t * 5)) ** 2
        } else {
          target = 0.05 + 0.035 * Math.sin((k / BARS) * TAU * 6 + t * 0.9)
        }
        m.bars[k] += (target - m.bars[k]) * (still ? 1 : target > m.bars[k] ? 0.55 : 0.14)
      }

      paint(ctx, element, m, voice, t)
      if (!still) frame = requestAnimationFrame(render)
    }

    frame = requestAnimationFrame(render)
    const observer = new ResizeObserver(() => {
      if (reducedMotion.matches) render(performance.now())
    })
    observer.observe(element)
    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
    }
  }, [mode, level, spectrum])

  return (
    <div className="hud-stage" aria-hidden="true">
      <canvas ref={canvas} width="560" height="560" />
    </div>
  )
}
