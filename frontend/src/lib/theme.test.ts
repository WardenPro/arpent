import { describe, expect, it } from 'vitest'
import { applyTheme, nextTheme, readTheme } from './theme'

describe('theme', () => {
  it('defaults to dark, like the reference captures', () => {
    expect(readTheme()).toBe('dark')
  })

  it('ignores an unknown stored value', () => {
    localStorage.setItem('arpent.theme', 'sepia')
    expect(readTheme()).toBe('dark')
  })

  it('applies and persists the choice', () => {
    applyTheme('light')
    expect(document.documentElement.classList.contains('light')).toBe(true)
    expect(document.documentElement.classList.contains('dark')).toBe(false)
    expect(readTheme()).toBe('light')
  })

  it('alternates', () => {
    expect(nextTheme('dark')).toBe('light')
    expect(nextTheme('light')).toBe('dark')
  })
})
