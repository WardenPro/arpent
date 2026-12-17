import { describe, expect, it } from 'vitest'
import { LABELS, shownTools, toolLabel } from './tool-labels'

describe('tool labels', () => {
  it('names every known tool in words, each its own', () => {
    for (const [name, label] of Object.entries(LABELS)) {
      expect(label.trim(), name).not.toBe('')
      expect(label, name).not.toBe(name)
      expect(toolLabel(name)).toBe(label)
    }
    expect(new Set(Object.values(LABELS)).size).toBe(Object.keys(LABELS).length)
    expect(toolLabel('dvf_stats')).toBe('Prix DVF')
  })

  it('keeps an unknown tool’s name and leaves the list helpers out', () => {
    expect(toolLabel('outil_inconnu')).toBe('outil_inconnu')
    expect(shownTools(['dossier', 'list_sites', 'pois'])).toEqual(['dossier', 'pois'])
  })
})
