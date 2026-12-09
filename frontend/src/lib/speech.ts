/**
 * Dictation for the search box, through the browser's Web Speech API (fr-FR).
 * Chrome, Edge and Safari have it; Firefox does not, and there the mic button
 * is simply not shown. A server-side Whisper fallback can come with the
 * assistant's providers (Lot 4) — it needs a model, this needs nothing.
 */

interface RecognitionResult {
  0: { transcript: string }
  isFinal: boolean
}

interface RecognitionEvent {
  resultIndex: number
  results: ArrayLike<RecognitionResult>
}

export interface Recognition {
  lang: string
  interimResults: boolean
  continuous: boolean
  onresult: ((e: RecognitionEvent) => void) | null
  onerror: ((e: { error: string }) => void) | null
  onend: (() => void) | null
  start(): void
  stop(): void
}

type RecognitionCtor = new () => Recognition

function ctor(): RecognitionCtor | null {
  const w = globalThis as unknown as Record<string, RecognitionCtor | undefined>
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null
}

export function speechSupported(): boolean {
  return ctor() !== null
}

export interface ListenHandlers {
  /** Called with the running transcript; `final` once the phrase is settled. */
  onText: (text: string, final: boolean) => void
  onEnd: () => void
  onError?: (code: string) => void
}

/** Starts listening; returns the function that stops it. */
export function listen({ onText, onEnd, onError }: ListenHandlers): () => void {
  const Ctor = ctor()
  if (!Ctor) {
    onEnd()
    return () => {}
  }
  const rec = new Ctor()
  rec.lang = 'fr-FR'
  rec.interimResults = true
  rec.continuous = false
  rec.onresult = (e) => {
    let text = ''
    let final = false
    for (const result of Array.from(e.results)) {
      text += result[0].transcript
      final ||= result.isFinal
    }
    onText(text.trim(), final)
  }
  rec.onerror = (e) => onError?.(e.error)
  rec.onend = onEnd
  rec.start()
  return () => rec.stop()
}
