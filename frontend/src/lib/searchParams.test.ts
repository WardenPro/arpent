import { describe, expect, it } from 'vitest'
import {
  applyParsed,
  chipsFromFilters,
  clearFilters,
  drawerCount,
  filtersFromParams,
  paramsFromFilters,
  removeChip,
} from './searchParams'

describe('searchParams', () => {
  it('round-trips filters through the URL, dropping defaults', () => {
    const filters = filtersFromParams(
      new URLSearchParams('kind=for_rent&city=La+Ciotat&price_max=400000&sort=recent&q=vue+mer'),
    )
    expect(filters).toEqual({
      kind: 'for_rent',
      city: 'La Ciotat',
      price_max: 400000,
      sort: 'recent',
      q: 'vue mer',
    })
    expect(paramsFromFilters(filters).toString()).toBe(
      'city=La+Ciotat&kind=for_rent&price_max=400000&q=vue+mer',
    )
    expect(paramsFromFilters({ kind: 'for_sale', q: '' }).toString()).toBe('')
  })

  it('ignores values the API would reject', () => {
    const filters = filtersFromParams(
      new URLSearchParams('kind=boat&price_max=abc&rooms_min=-2&dpe_max=Z&city=%20&sort=random'),
    )
    expect(filters).toEqual({})
  })

  it('derives one chip per filter and per keyword', () => {
    const chips = chipsFromFilters({
      property_type: 'apartment',
      city: 'La Ciotat',
      q: 'vue mer, piscine',
      price_max: 400000,
      dpe_max: 'C',
      seller_kind: 'private',
    })
    expect(chips.map((c) => c.label.replace(/\u202f/g, ' '))).toEqual([
      'Appartement',
      'La Ciotat',
      '≤ 400 000 €',
      'DPE C ou mieux',
      'Particulier',
      'Vue mer',
      'Piscine',
    ])
  })

  it('removes a chip, a keyword term, or everything', () => {
    const filters = {
      kind: 'for_rent' as const,
      city: 'Nancy',
      q: 'vue mer, piscine',
      near: '48.6,6.1',
      radius_km: 5,
    }
    expect(removeChip(filters, { field: 'city', label: 'Nancy' })).not.toHaveProperty('city')
    expect(removeChip(filters, { field: 'q', label: 'Piscine', value: 'piscine' }).q).toBe(
      'vue mer',
    )
    expect(
      removeChip({ q: 'vue mer' }, { field: 'q', label: 'Vue mer', value: 'vue mer' }).q,
    ).toBeUndefined()
    const noNear = removeChip(filters, { field: 'near', label: '' })
    expect(noNear).not.toHaveProperty('near')
    expect(noNear).not.toHaveProperty('radius_km')
    expect(clearFilters({ ...filters, sort: 'discount' })).toEqual({
      kind: 'for_rent',
      sort: 'discount',
    })
  })

  it('counts the drawer filters and applies a parsed query', () => {
    expect(drawerCount({ property_type: 'house', price_max: 1, city: 'x', q: 'y' })).toBe(2)
    expect(
      applyParsed(
        { kind: 'for_sale', sort: 'discount', city: 'Old' },
        { city: 'Paris', rooms_min: 3, junk: null },
      ),
    ).toEqual({ city: 'Paris', rooms_min: 3, kind: 'for_sale', sort: 'discount' })
    expect(applyParsed({ kind: 'for_sale' }, { kind: 'for_rent' }).kind).toBe('for_rent')
  })
})
