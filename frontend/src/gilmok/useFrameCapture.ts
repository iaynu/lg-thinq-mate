import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'

// 화면 인식: 사용자가 허락한 이 탭의 화면에서 플레이어 영역만 잘라 최근 몇 장을 메모리에만 둡니다.
// 질문할 때만 서버로 보내며, 끄거나 공유를 멈추면 바로 비웁니다.
// 크롬의 Region Capture(CropTarget, cropTo)를 쓰므로 데스크톱 Chrome·Edge에서만 동작합니다.

export type FrameShot = { time_sec: number; data: string }
export type CaptureState = 'off' | 'starting' | 'on' | 'unsupported'

type CropTarget = object
type CroppableTrack = MediaStreamTrack & { cropTo(target: CropTarget | null): Promise<void> }
declare global {
  interface Window { CropTarget?: { fromElement(element: Element): Promise<CropTarget> } }
}

const KEEP = 3
const EVERY_MS = 1000
const MAX_WIDTH = 960

function supported() {
  return typeof navigator.mediaDevices?.getDisplayMedia === 'function' && typeof window.CropTarget?.fromElement === 'function'
}

/** 화면이 거의 검은색인지. 보호된 영상이나 아직 그려지지 않은 화면은 보내지 않고 영상 구간 분석으로 넘깁니다. */
export function isBlank(pixels: Uint8ClampedArray) {
  let brightest = 0
  for (let index = 0; index < pixels.length; index += 4) {
    brightest = Math.max(brightest, 0.299 * pixels[index] + 0.587 * pixels[index + 1] + 0.114 * pixels[index + 2])
  }
  return brightest < 24
}

function base64(blob: Blob) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1] ?? '')
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(blob)
  })
}

export function useFrameCapture(target: RefObject<HTMLElement | null>, now: () => number | null) {
  const stream = useRef<MediaStream | null>(null)
  const video = useRef<HTMLVideoElement | null>(null)
  const buffer = useRef<FrameShot[]>([])
  const clock = useRef(now)
  const [state, setState] = useState<CaptureState>(() => supported() ? 'off' : 'unsupported')
  const [error, setError] = useState('')
  const [blank, setBlank] = useState(false)
  clock.current = now

  const stop = useCallback(() => {
    stream.current?.getTracks().forEach((track) => track.stop())
    stream.current = null
    if (video.current) video.current.srcObject = null
    video.current = null
    buffer.current = []
    setBlank(false)
    setState((value) => value === 'unsupported' ? value : 'off')
  }, [])

  /** 지금 화면을 한 장 잡습니다. 플레이어가 준비되지 않았으면 null입니다. */
  const grab = useCallback(async (): Promise<FrameShot | null> => {
    const element = video.current
    const time = clock.current()
    if (!element || !stream.current || time == null || !element.videoWidth) return null
    const scale = Math.min(1, MAX_WIDTH / element.videoWidth)
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(element.videoWidth * scale)
    canvas.height = Math.round(element.videoHeight * scale)
    const context = canvas.getContext('2d', { willReadFrequently: true })
    if (!context) return null
    context.drawImage(element, 0, 0, canvas.width, canvas.height)
    const dark = isBlank(context.getImageData(0, 0, canvas.width, canvas.height).data)
    setBlank(dark)
    if (dark) return null
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.82))
    return blob ? { time_sec: Math.round(time * 10) / 10, data: await base64(blob) } : null
  }, [])

  const start = useCallback(async () => {
    const element = target.current
    if (!element || !supported()) return
    setError('')
    setState('starting')
    let media: MediaStream | null = null
    try {
      media = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: { ideal: 5, max: 10 } }, audio: false,
        // 이 탭을 고르도록 안내합니다. 다른 화면은 아래 cropTo 단계에서 거절됩니다.
        preferCurrentTab: true, selfBrowserSurface: 'include', surfaceSwitching: 'exclude', monitorTypeSurfaces: 'exclude',
      } as DisplayMediaStreamOptions)
      const [track] = media.getVideoTracks() as CroppableTrack[]
      if (track.getSettings().displaySurface !== 'browser') throw new Error('길목 탭을 선택해 공유해 주세요.')
      // 다른 탭을 골랐다면 이 탭의 요소로 자를 수 없어 실패합니다.
      await track.cropTo(await window.CropTarget!.fromElement(element)).catch(() => {
        throw new Error('길목 탭을 선택해 공유해 주세요.')
      })
      const player = document.createElement('video')
      player.muted = true
      player.srcObject = media
      await player.play()
      track.addEventListener('ended', stop)
      stream.current = media
      video.current = player
      buffer.current = []
      setState('on')
    } catch (failure) {
      media?.getTracks().forEach((track) => track.stop())
      setState('off')
      if (!(failure instanceof DOMException && failure.name === 'NotAllowedError')) {
        setError(failure instanceof Error ? failure.message : '화면 인식을 시작하지 못했어요.')
      }
    }
  }, [target, stop])

  // 켜져 있는 동안 1초마다 한 장씩, 최근 3장만 둡니다.
  useEffect(() => {
    if (state !== 'on') return
    let busy = false
    const timer = setInterval(() => {
      if (busy) return
      busy = true
      void grab().then((shot) => {
        if (shot) buffer.current = [...buffer.current, shot].slice(-KEEP)
      }).finally(() => { busy = false })
    }, EVERY_MS)
    return () => clearInterval(timer)
  }, [state, grab])

  useEffect(() => stop, [stop])

  /** 질문한 순간의 화면: 직전 한 장과 지금 한 장 */
  const moment = useCallback(async (): Promise<FrameShot[]> => {
    const current = await grab()
    const before = buffer.current.filter((shot) => !current || shot.time_sec < current.time_sec - 0.5).slice(-1)
    return [...before, ...(current ? [current] : [])]
  }, [grab])

  return { state, error, blank, start, stop, moment }
}
