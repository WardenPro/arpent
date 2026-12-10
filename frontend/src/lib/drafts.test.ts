import { describe, expect, it, vi } from 'vitest'
import { readDraft, writeDraft } from './drafts'

describe('drafts', () => {
  it('keeps a draft per conversation and forgets an emptied one', () => {
    writeDraft('a', 'Appartement à Nancy')
    writeDraft('b', 'Maison à Metz')
    expect(readDraft('a')).toBe('Appartement à Nancy')
    expect(readDraft('b')).toBe('Maison à Metz')
    writeDraft('a', '')
    expect(readDraft('a')).toBe('')
    expect(sessionStorage.getItem('arpent.draft.a')).toBeNull()
  })

  it('does without storage when the browser refuses it', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError')
    })
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('SecurityError')
    })
    expect(() => writeDraft('a', 'texte')).not.toThrow()
    expect(readDraft('a')).toBe('')
    vi.restoreAllMocks()
  })
})
