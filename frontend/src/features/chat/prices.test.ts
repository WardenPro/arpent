import { describe, expect, it } from 'vitest'
import type { ModelOut } from '../../api/client'
import { optionLabel, priceLabel } from './prices'

const RAPIDE: ModelOut = {
  id: 'local/rapide',
  label: 'Rapide',
  provider: 'local',
  tools: true,
  vision: false,
  default: true,
  price_level: 1,
}

describe('relative prices', () => {
  it('shows free, then one, two or three dollar signs, never more', () => {
    expect([0, 1, 2, 3, 9].map(priceLabel)).toEqual(['gratuit', '$', '$$', '$$$', '$$$'])
    expect(priceLabel(-1)).toBe('gratuit')
  })

  it('adds the price to the label only when there is a choice', () => {
    expect(optionLabel(RAPIDE, true)).toBe('Rapide · $')
    expect(optionLabel({ ...RAPIDE, price_level: 0 }, true)).toBe('Rapide · gratuit')
    expect(optionLabel(RAPIDE, false)).toBe('Rapide')
  })
})
