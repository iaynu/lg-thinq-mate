import { useCallback, useEffect, useRef, useState } from 'react'

const STORAGE_KEY = 'gilmok-narration'

function koreanVoice() {
  return window.speechSynthesis?.getVoices().find((voice) => voice.lang.toLowerCase().startsWith('ko') && voice.localService)
}

/**
 * 길목 화면 안내를 소리로 읽습니다. 자비스 음성 세션이 열려 있으면 자비스가 말하고,
 * 그렇지 않으면 기기의 한국어 음성으로 읽습니다. 두 소리가 겹치면 자비스 마이크가 안내를 사용자 말로 듣기 때문입니다.
 */
export function useNarrator(report: (message: string) => void) {
  const [enabled, setEnabled] = useState(() => {
    try { return sessionStorage.getItem(STORAGE_KEY) !== 'off' } catch { return true }
  })
  const [speaking, setSpeaking] = useState(false)
  const assistant = useRef<((text: string) => boolean) | null>(null)
  const waiting = useRef<string[]>([])
  const playing = useRef(0)
  const warned = useRef(false)
  const notify = useRef(report)
  notify.current = report

  const read = useCallback((text: string) => {
    const speaker = window.speechSynthesis
    const voice = koreanVoice()
    if (!speaker || !voice) {
      // Chrome은 음성 목록을 늦게 채웁니다. 목록이 비어 있으면 voiceschanged까지 기다립니다.
      if (speaker && !speaker.getVoices().length) {
        waiting.current = [...waiting.current, text].slice(-4)
      } else if (!warned.current) {
        warned.current = true
        notify.current('기기의 한국어 음성 안내를 사용할 수 없어요. 화면 안내를 읽어 주세요.')
      }
      return
    }
    const line = new SpeechSynthesisUtterance(text)
    line.lang = voice.lang
    line.voice = voice
    const done = () => {
      playing.current = Math.max(0, playing.current - 1)
      if (!playing.current) setSpeaking(false)
    }
    line.onend = done
    line.onerror = done
    playing.current += 1
    setSpeaking(true)
    speaker.speak(line)
  }, [])

  const silence = useCallback(() => {
    waiting.current = []
    window.speechSynthesis?.cancel()
    playing.current = 0
    setSpeaking(false)
  }, [])

  useEffect(() => {
    const speaker = window.speechSynthesis
    if (!speaker) return
    speaker.getVoices()
    const onVoices = () => waiting.current.splice(0).forEach(read)
    speaker.addEventListener('voiceschanged', onVoices)
    // 일부 브라우저는 재생이 끝나도 onend를 보내지 않아 잠금이 풀리지 않을 수 있습니다.
    const watchdog = setInterval(() => {
      if (playing.current && !speaker.speaking && !speaker.pending) {
        playing.current = 0
        setSpeaking(false)
      }
    }, 1000)
    return () => {
      speaker.removeEventListener('voiceschanged', onVoices)
      clearInterval(watchdog)
      speaker.cancel()
    }
  }, [read])

  /** `force`는 안내를 꺼 둔 상태에서도 사용자가 직접 누른 다시 듣기를 읽게 합니다. */
  const say = useCallback((text: string, force = false) => {
    if (!text || !(enabled || force)) return
    if (assistant.current?.(text)) return
    read(text)
  }, [enabled, read])

  function toggle() {
    const next = !enabled
    setEnabled(next)
    try { sessionStorage.setItem(STORAGE_KEY, next ? 'on' : 'off') } catch { /* 저장하지 못해도 이번 화면에서는 적용됩니다. */ }
    if (!next) silence()
  }

  return { enabled, speaking, assistant, say, silence, toggle }
}
