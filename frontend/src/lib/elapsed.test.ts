import { describe, expect, it } from 'vitest'
import { elapsed } from './elapsed'

describe('elapsed', () => {
  it('reads like a person would say it', () => {
    expect(elapsed(-3)).toBe('0 s')
    expect(elapsed(45.9)).toBe('45 s')
    expect(elapsed(72)).toBe('1 min 12 s')
    expect(elapsed(605)).toBe('10 min 05 s')
    expect(elapsed(3780)).toBe('1 h 03 min')
  })
})
