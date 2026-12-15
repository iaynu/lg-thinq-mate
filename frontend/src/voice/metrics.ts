export type ProviderUsage = {
  input_tokens?: number
  output_tokens?: number
  input_token_details?: {
    text_tokens?: number
    audio_tokens?: number
    image_tokens?: number
    cached_tokens?: number
    cached_tokens_details?: { text_tokens?: number; audio_tokens?: number; image_tokens?: number }
  }
  output_token_details?: { text_tokens?: number; audio_tokens?: number }
}

export type SessionUsage = {
  input: number
  output: number
  uncachedText: number
  cachedText: number
  uncachedAudio: number
  cachedAudio: number
  uncachedImage: number
  cachedImage: number
  outputText: number
  outputAudio: number
  priced: boolean
}

export const emptyUsage: SessionUsage = {
  input: 0, output: 0, uncachedText: 0, cachedText: 0, uncachedAudio: 0, cachedAudio: 0,
  uncachedImage: 0, cachedImage: 0, outputText: 0, outputAudio: 0, priced: true,
}

export function addUsage(current: SessionUsage, usage: ProviderUsage): SessionUsage {
  const input = usage.input_token_details
  const output = usage.output_token_details
  const cachedText = input?.cached_tokens_details?.text_tokens ?? 0
  const cachedAudio = input?.cached_tokens_details?.audio_tokens ?? 0
  const cachedImage = input?.cached_tokens_details?.image_tokens ?? 0
  const uncachedText = Math.max(0, (input?.text_tokens ?? 0) - cachedText)
  const uncachedAudio = Math.max(0, (input?.audio_tokens ?? 0) - cachedAudio)
  const uncachedImage = Math.max(0, (input?.image_tokens ?? 0) - cachedImage)
  const outputAudio = output?.audio_tokens ?? 0
  const inputs = usage.input_tokens ?? 0
  const outputs = usage.output_tokens ?? 0
  return {
    input: current.input + inputs,
    output: current.output + outputs,
    cachedText: current.cachedText + cachedText,
    cachedAudio: current.cachedAudio + cachedAudio,
    cachedImage: current.cachedImage + cachedImage,
    uncachedText: current.uncachedText + uncachedText,
    uncachedAudio: current.uncachedAudio + uncachedAudio,
    uncachedImage: current.uncachedImage + uncachedImage,
    outputText: current.outputText + Math.max(0, outputs - outputAudio),
    outputAudio: current.outputAudio + outputAudio,
    priced: current.priced && (inputs === 0 || Boolean(input)) && (outputs === 0 || Boolean(output)) &&
      (input?.cached_tokens ?? 0) === cachedText + cachedAudio + cachedImage &&
      inputs === cachedText + cachedAudio + cachedImage + uncachedText + uncachedAudio + uncachedImage,
  }
}

const PRICES: Record<string, number[]> = {
  'gpt-realtime-2.1-mini': [0.60, 0.06, 10, 0.30, 0.80, 0.08, 2.40, 20],
  'gpt-realtime-2.1': [4, 0.40, 32, 0.40, 5, 0.50, 24, 64],
}

export function estimateUsd(usage: SessionUsage, model: string | undefined): number | null {
  const prices = model ? PRICES[model] : undefined
  if (!prices || !usage.priced || !(usage.input || usage.output)) return null
  const counts = [
    usage.uncachedText, usage.cachedText, usage.uncachedAudio, usage.cachedAudio,
    usage.uncachedImage, usage.cachedImage, usage.outputText, usage.outputAudio,
  ]
  return counts.reduce((sum, count, index) => sum + count * prices[index], 0) / 1_000_000
}

export function latencySummary(samples: number[]) {
  if (!samples.length) return null
  const sorted = [...samples].sort((first, second) => first - second)
  return {
    count: samples.length,
    average: Math.round(samples.reduce((sum, sample) => sum + sample, 0) / samples.length),
    p50: sorted[Math.ceil(sorted.length * 0.50) - 1],
    p95: sorted[Math.ceil(sorted.length * 0.95) - 1],
  }
}
