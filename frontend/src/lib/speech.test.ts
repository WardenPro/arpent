import { afterEach, describe, expect, it, vi } from 'vitest'
import { listen, speechSupported, type Recognition } from './speech'

class FakeRecognition implements Partial<Recognition> {
  static last: FakeRecognition
  lang = ''
  onresult: Recognition['onresult'] = null
  onerror: Recognition['onerror'] = null
  onend: Recognition['onend'] = null
  start = vi.fn()
  stop = vi.fn()
  constructor() {
    FakeRecognition.last = this
  }
}

afterEach(() => vi.unstubAllGlobals())

describe('speech', () => {
  it('is unsupported without the API and ends at once', () => {
    expect(speechSupported()).toBe(false)
    const onEnd = vi.fn()
    listen({ onText: vi.fn(), onEnd })()
    expect(onEnd).toHaveBeenCalled()
  })

  it('streams French transcripts and stops', () => {
    vi.stubGlobal('webkitSpeechRecognition', FakeRecognition)
    expect(speechSupported()).toBe(true)
    const onText = vi.fn()
    const onError = vi.fn()
    const stop = listen({ onText, onEnd: vi.fn(), onError })
    const rec = FakeRecognition.last
    expect(rec.lang).toBe('fr-FR')
    expect(rec.start).toHaveBeenCalled()
    rec.onresult?.({
      resultIndex: 0,
      results: [
        { 0: { transcript: 'appartement ' }, isFinal: true },
        { 0: { transcript: 'vue mer ' }, isFinal: false },
      ],
    })
    expect(onText).toHaveBeenCalledWith('appartement vue mer', true)
    rec.onerror?.({ error: 'not-allowed' })
    expect(onError).toHaveBeenCalledWith('not-allowed')
    stop()
    expect(rec.stop).toHaveBeenCalled()
  })
})
