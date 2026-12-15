export const MIC_CONSTRAINTS = {
  channelCount: 1,
  echoCancellation: true,
  noiseSuppression: true,
  autoGainControl: true,
}

export type MicrophoneSettings = Pick<MediaTrackSettings, 'noiseSuppression' | 'echoCancellation' | 'autoGainControl'>

export async function openMicrophone(signal: AbortSignal): Promise<MediaStream> {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error('마이크를 사용하려면 localhost 또는 HTTPS에서 페이지를 열어 주세요.')
  }

  let stream: MediaStream
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: MIC_CONSTRAINTS })
  } catch (error) {
    const name = error instanceof DOMException ? error.name : ''
    if (name === 'NotAllowedError' || name === 'SecurityError') {
      throw new Error('마이크 권한이 필요합니다. 주소창의 사이트 설정에서 마이크를 허용해 주세요.')
    }
    if (name === 'NotFoundError') throw new Error('사용할 수 있는 마이크를 찾지 못했습니다.')
    if (name === 'NotReadableError') throw new Error('마이크를 열 수 없습니다. 장치 연결과 사용 중인 앱을 확인해 주세요.')
    throw new Error('마이크를 시작할 수 없습니다.')
  }

  if (signal.aborted) {
    stream.getTracks().forEach((track) => track.stop())
    signal.throwIfAborted()
  }
  return stream
}
