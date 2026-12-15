import { useEffect, useRef, useState } from 'react'
import { openMicrophone, type MicrophoneSettings } from './microphone.ts'

type WakeStatus = 'off' | 'arming' | 'armed'
const LOOPBACK = ['localhost', '127.0.0.1', '[::1]']

export function useWakeWord(available: boolean, paused: boolean, onDetected: (audio: string) => void) {
  const [enabled, setEnabled] = useState(false)
  const [phase, setPhase] = useState<WakeStatus>('off')
  const [settings, setSettings] = useState<MicrophoneSettings | null>(null)
  const [error, setError] = useState<string | null>(null)
  const detect = useRef(onDetected)

  useEffect(() => { detect.current = onDetected }, [onDetected])

  const localBrowser = LOOPBACK.includes(location.hostname)
  const supported = Boolean(window.AudioWorkletNode) && localBrowser

  useEffect(() => {
    if (!enabled || !available || paused || !supported) {
      setPhase('off')
      setSettings(null)
      return
    }

    const controller = new AbortController()
    const { signal } = controller
    let context: AudioContext | undefined
    let stream: MediaStream | undefined
    let node: AudioWorkletNode | undefined
    let socket: WebSocket | undefined
    let timeout: ReturnType<typeof setTimeout> | undefined

    function close() {
      if (signal.aborted) return
      controller.abort()
      clearTimeout(timeout)
      if (socket) {
        socket.onmessage = null
        socket.onerror = null
        socket.onclose = null
        socket.close()
      }
      node?.port.close()
      stream?.getTracks().forEach((track) => {
        track.onended = null
        track.stop()
      })
      void context?.close().catch(() => undefined)
    }

    function fail(message: string) {
      if (signal.aborted) return
      close()
      setSettings(null)
      setPhase('off')
      setEnabled(false)
      setError(message)
    }

    async function arm() {
      setPhase('arming')
      try {
        context = new AudioContext()
        void context.resume().catch(() => undefined)
        stream = await openMicrophone(signal)
        const track = stream.getAudioTracks()[0]
        if (!track) throw new Error('마이크 오디오 트랙을 찾지 못했습니다.')
        setSettings(track.getSettings())
        track.onended = () => fail('마이크 연결이 끊겨 호출어 대기를 종료했습니다.')
        await context.audioWorklet.addModule('/wake-pcm.worklet.js')
        signal.throwIfAborted()

        node = new AudioWorkletNode(context, 'wake-pcm')
        const url = new URL('/api/wake/listen', location.href)
        url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
        socket = new WebSocket(url)
        timeout = setTimeout(() => fail('로컬 호출어 모델의 연결 시간이 초과되었습니다.'), 12000)
        socket.onerror = () => fail('로컬 호출어 서비스에 연결할 수 없습니다.')
        socket.onclose = () => fail('로컬 호출어 연결이 종료되었습니다.')
        socket.onmessage = ({ data }) => {
          if (!node || !context || !stream || signal.aborted) return
          const message = JSON.parse(data)
          switch (message.type) {
            case 'ready':
              clearTimeout(timeout)
              node.port.onmessage = ({ data: frame }) => {
                if (socket?.readyState === WebSocket.OPEN && socket.bufferedAmount < 32000) socket.send(frame)
              }
              context.createMediaStreamSource(stream).connect(node).connect(context.destination)
              setPhase('armed')
              break
            case 'detected':
              if (typeof message.audio !== 'string') return
              close()
              setSettings(null)
              setPhase('off')
              detect.current(message.audio)
              break
            case 'error':
              fail(typeof message.detail === 'string' ? message.detail : '로컬 호출어 감지 중 오류가 발생했습니다.')
              break
          }
        }
      } catch (error) {
        fail(error instanceof Error ? error.message : '로컬 호출어 감지를 시작할 수 없습니다.')
      }
    }

    function onPageHide() {
      close()
      setEnabled(false)
      setSettings(null)
      setPhase('off')
    }

    window.addEventListener('pagehide', onPageHide)
    void arm()
    return () => {
      window.removeEventListener('pagehide', onPageHide)
      close()
    }
  }, [available, enabled, paused, supported])

  function toggle() {
    setError(null)
    setEnabled(!enabled)
  }

  return { enabled, phase, settings, error, supported, toggle }
}
