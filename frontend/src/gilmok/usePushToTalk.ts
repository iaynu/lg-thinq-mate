import { useEffect, useRef, useState } from 'react'
import { openMicrophone } from '../voice/microphone'

type Capture = {
  controller: AbortController
  context: AudioContext
  stream?: MediaStream
  node?: AudioWorkletNode
  frames: ArrayBuffer[]
  timer?: ReturnType<typeof setTimeout>
}

function dispose(capture: Capture) {
  capture.controller.abort()
  clearTimeout(capture.timer)
  capture.node?.port.close()
  capture.stream?.getTracks().forEach((track) => track.stop())
  void capture.context.close().catch(() => undefined)
}

export function usePushToTalk(submit: (audio: Blob) => Promise<void>, report: (message: string) => void) {
  const session = useRef<Capture | null>(null)
  const [status, setStatus] = useState<'idle' | 'opening' | 'recording' | 'checking'>('idle')

  useEffect(() => {
    function onBlur() {
      if (!session.current) return
      dispose(session.current)
      session.current = null
      setStatus('idle')
    }
    window.addEventListener('blur', onBlur)
    return () => {
      window.removeEventListener('blur', onBlur)
      if (session.current) dispose(session.current)
      session.current = null
    }
  }, [])

  async function start() {
    if (session.current || status === 'checking') return
    if (!window.AudioContext || !window.AudioWorkletNode) {
      report('이 브라우저에서는 승인 버튼으로 답해 주세요.')
      return
    }
    const capture: Capture = { controller: new AbortController(), context: new AudioContext(), frames: [] }
    session.current = capture
    setStatus('opening')
    try {
      void capture.context.resume().catch(() => undefined)
      capture.stream = await openMicrophone(capture.controller.signal)
      await capture.context.audioWorklet.addModule('/wake-pcm.worklet.js')
      capture.controller.signal.throwIfAborted()
      const node = new AudioWorkletNode(capture.context, 'wake-pcm')
      capture.node = node
      node.port.onmessage = ({ data }: MessageEvent<ArrayBuffer>) => {
        if (session.current === capture && capture.frames.length < 150) capture.frames.push(data)
      }
      capture.context.createMediaStreamSource(capture.stream).connect(node).connect(capture.context.destination)
      capture.timer = setTimeout(() => {
        if (session.current === capture) {
          void end(true)
          report('6초 안에 마이크 버튼을 놓아 주세요.')
        }
      }, 6000)
      setStatus('recording')
    } catch (error) {
      if (session.current !== capture) return
      dispose(capture)
      session.current = null
      setStatus('idle')
      report(error instanceof Error ? `${error.message} 화면 버튼으로도 답할 수 있어요.` : '마이크를 열 수 없어요.')
    }
  }

  async function end(cancelled = false) {
    const capture = session.current
    if (!capture) return
    session.current = null
    dispose(capture)
    if (cancelled || capture.frames.length < 7) {
      setStatus('idle')
      if (!cancelled) report('마이크 버튼을 누른 채 짧게 ‘응’ 또는 ‘아니’라고 말해 주세요.')
      return
    }
    setStatus('checking')
    try {
      await submit(new Blob(capture.frames, { type: 'application/octet-stream' }))
    } catch (error) {
      report(error instanceof Error ? error.message : '음성 응답을 확인할 수 없어요.')
    } finally {
      setStatus('idle')
    }
  }

  return { start, end, status }
}
