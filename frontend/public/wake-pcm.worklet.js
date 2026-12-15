const TARGET_RATE = 16000
const CHUNK_SAMPLES = 640

class WakePcm extends AudioWorkletProcessor {
  constructor() {
    super()
    this.interval = sampleRate / TARGET_RATE
    this.position = 0
    this.sum = 0
    this.count = 0
    this.chunk = new Int16Array(CHUNK_SAMPLES)
    this.offset = 0
  }

  process(inputs) {
    const channel = inputs[0]?.[0]
    if (!channel) return true

    for (const sample of channel) {
      this.position += 1
      this.sum += sample
      this.count += 1
      if (this.position < this.interval) continue

      const value = Math.max(-1, Math.min(1, this.sum / this.count))
      this.chunk[this.offset++] = Math.round(value * (value < 0 ? 32768 : 32767))
      this.position -= this.interval
      this.sum = 0
      this.count = 0
      if (this.offset === CHUNK_SAMPLES) {
        this.port.postMessage(this.chunk.buffer, [this.chunk.buffer])
        this.chunk = new Int16Array(CHUNK_SAMPLES)
        this.offset = 0
      }
    }
    return true
  }
}

registerProcessor('wake-pcm', WakePcm)
