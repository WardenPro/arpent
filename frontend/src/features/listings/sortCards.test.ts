import { describe, expect, it } from 'vitest'
import { makeCard } from '../../test/utils'
import { sortCards } from './sortCards'

describe('sortCards', () => {
  const cards = [
    makeCard('a', { price: 300, price_per_sqm: 10, surface: 30, first_seen_at: 1 }),
    makeCard('b', { price: null, price_per_sqm: 30, surface: 90, first_seen_at: 3 }),
    makeCard('c', { price: 100, price_per_sqm: 20, surface: null, first_seen_at: 2 }),
  ]
  const ids = (sort: Parameters<typeof sortCards>[1]) => sortCards(cards, sort).map((c) => c.id)

  it('keeps the assistant’s order for « Pertinence »', () => {
    expect(ids('relevance')).toEqual(['a', 'b', 'c'])
  })

  it('sorts by the figure asked for, an ad without it last', () => {
    expect(ids('price_asc')).toEqual(['c', 'a', 'b'])
    expect(ids('price_desc')).toEqual(['a', 'c', 'b'])
    expect(ids('ppsqm_desc')).toEqual(['b', 'c', 'a'])
    expect(ids('surface_desc')).toEqual(['b', 'a', 'c'])
    expect(ids('recent')).toEqual(['b', 'c', 'a'])
  })
})
