import { existsSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { describe, expect, it } from 'vitest'
import type { SearchFilters } from '../api/client'
import {
  applyParsed,
  chipsFromFilters,
  clearFilters,
  drawerCount,
  filtersFromParams,
  paramsFromFilters,
  removeChip,
} from './searchParams'

// Shared with the Python tests. Looked for upwards: the mutation run copies the front
// two folders deeper (`frontend/.stryker-tmp/sandbox-…`), where no relative path holds.
function contract(name: string) {
  let dir = process.cwd()
  while (!existsSync(join(dir, 'tests/contracts', name)) && dir !== dirname(dir)) dir = dirname(dir)
  return JSON.parse(readFileSync(join(dir, 'tests/contracts', name), 'utf8')) as {
    filters: SearchFilters
    query: string
  }[]
}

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

  // The assistant saves searches in this very format: tests/test_assistant_actions.py
  // reads the same file.
  it.each(contract('explorer_queries.json'))('writes $query', ({ filters, query }) => {
    expect(paramsFromFilters(filters as SearchFilters).toString()).toBe(query)
    const { kind, ...rest } = filters
    expect(filtersFromParams(new URLSearchParams(query))).toEqual(
      kind === 'for_rent' ? filters : rest,
    )
  })

  it('keeps the furnished filter of a rental, and drops it from anything else', () => {
    const read = (q: string) => filtersFromParams(new URLSearchParams(q))
    for (const furnished of [true, false]) {
      const filters = { kind: 'for_rent' as const, furnished }
      expect(paramsFromFilters(filters).toString()).toBe(`furnished=${furnished}&kind=for_rent`)
      expect(read(`furnished=${furnished}&kind=for_rent`)).toEqual(filters)
      expect(chipsFromFilters(filters)).toEqual([
        { field: 'furnished', label: furnished ? 'Meublé' : 'Non meublé' },
      ])
      expect(drawerCount(filters)).toBe(1)
      expect(removeChip(filters, { field: 'furnished', label: '' })).toEqual({ kind: 'for_rent' })
      expect(paramsFromFilters({ ...filters, kind: 'for_sale' }).toString()).toBe('')
    }
    expect(read('furnished=true')).toEqual({})
    expect(read('kind=for_rent')).not.toHaveProperty('furnished')
    expect(read('furnished=maybe&kind=for_rent')).toEqual({ kind: 'for_rent' })
    expect(chipsFromFilters({ kind: 'for_rent', furnished: null })).toEqual([])
  })

  it('reads « meublé » in the search box on a page of rentals, not of sales', () => {
    expect(applyParsed({ kind: 'for_rent' }, { furnished: true }).furnished).toBe(true)
    expect(applyParsed({}, { kind: 'for_rent', furnished: false }).furnished).toBe(false)
    expect(applyParsed({ kind: 'for_sale' }, { furnished: true })).not.toHaveProperty('furnished')
    expect(
      applyParsed({ kind: 'for_rent' }, { kind: 'for_sale', furnished: true }),
    ).not.toHaveProperty('furnished')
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

// Régression : l'URL est l'état de l'explorateur, chaque champ doit y survivre.
describe('searchParams — bornes', () => {
  const parse = (q: string) => filtersFromParams(new URLSearchParams(q))

  it('reads every numeric field, keeps zero and decimals, drops the rest', () => {
    expect(
      parse(
        'price_min=0&price_max=1.5e5&surface_min=20.5&surface_max=80&rooms_min=3' +
          '&year_min=2015&year_max=2020&mileage_max=90000&radius_km=2.5&seen_days=7',
      ),
    ).toEqual({
      price_min: 0,
      price_max: 150000,
      surface_min: 20.5,
      surface_max: 80,
      rooms_min: 3,
      year_min: 2015,
      year_max: 2020,
      mileage_max: 90000,
      radius_km: 2.5,
      seen_days: 7,
    })
    expect(parse('price_max=Infinity&price_min=NaN&surface_min=&rooms_min=-0.5')).toEqual({})
  })

  it('trims strings and drops blank ones', () => {
    expect(parse('city=%20%20Nancy%20&q=%20vue%20mer%20&brand=&near=48.6,6.1')).toEqual({
      city: 'Nancy',
      q: 'vue mer',
      near: '48.6,6.1',
    })
  })

  it('enums are case-sensitive and closed', () => {
    expect(parse('property_type=Apartment&dpe_max=c&seller_kind=Pro&sort=Recent')).toEqual({})
    expect(parse('kind=car&property_type=land&dpe_max=G&seller_kind=pro&sort=ppsqm_desc')).toEqual({
      kind: 'car',
      property_type: 'land',
      dpe_max: 'G',
      seller_kind: 'pro',
      sort: 'ppsqm_desc',
    })
  })

  it('the view, the page and unknown parameters never become filters', () => {
    expect(parse('vue=carte&page=3&page_size=100&foo=bar&city=Nancy')).toEqual({ city: 'Nancy' })
  })

  it('writes a sorted URL, keeps zero and a non-default mode', () => {
    expect(paramsFromFilters({ q: 'piscine', price_min: 0, kind: 'car' }).toString()).toBe(
      'kind=car&price_min=0&q=piscine',
    )
    expect(
      paramsFromFilters({ sort: 'recent', kind: 'for_sale', city: undefined }).toString(),
    ).toBe('')
    expect(paramsFromFilters({ sort: 'discount' }).toString()).toBe('sort=discount')
  })

  it('round-trips every filter in any order', () => {
    const all = {
      kind: 'for_rent' as const,
      q: 'vue mer, piscine',
      property_type: 'house' as const,
      city: 'Saint-Étienne',
      zipcode: '42000',
      department: '2A',
      price_min: 1,
      price_max: 2,
      surface_min: 3,
      surface_max: 4,
      rooms_min: 5,
      dpe_max: 'C' as const,
      seller_kind: 'private' as const,
      brand: 'Citroën',
      model: 'C3',
      year_min: 2010,
      year_max: 2020,
      mileage_max: 100000,
      fuel: 'diesel',
      gearbox: 'manuelle',
      near: '48.69,6.18',
      radius_km: 5,
      seen_days: 30,
      sort: 'discount' as const,
    }
    expect(filtersFromParams(paramsFromFilters(all))).toEqual(all)
    const reversed = Object.fromEntries(Object.entries(all).reverse())
    expect(paramsFromFilters(reversed).toString()).toBe(paramsFromFilters(all).toString())
  })

  it('labels every chip in a fixed order, the mode and the sort have none', () => {
    const chips = chipsFromFilters({
      kind: 'for_rent',
      sort: 'price_asc',
      q: 'balcon',
      near: '48.69,6.18',
      mileage_max: 90000,
      year_min: 2015,
      model: '208',
      brand: 'Peugeot',
      seen_days: 7,
      seller_kind: 'pro',
      rooms_min: 2,
      surface_max: 80,
      surface_min: 20,
      price_min: 100000,
      department: '54',
      zipcode: '54000',
      city: 'Nancy',
      property_type: 'other',
    })
    expect(chips.map((c) => c.label.replace(/\u202f/g, ' '))).toEqual([
      'Autre',
      'Nancy',
      '54000',
      'Dépt. 54',
      '≥ 100 000 €',
      '≥ 20 m²',
      '≤ 80 m²',
      '2 pièces et +',
      'Professionnel',
      'Vues depuis 7 j',
      'Peugeot',
      '208',
      'Depuis 2015',
      '≤ 90 000 km',
      'Autour d’un point',
      'Balcon',
    ])
    expect(chips.find((c) => c.field === 'q')).toEqual({
      field: 'q',
      value: 'balcon',
      label: 'Balcon',
    })
  })

  it('a zero filter still has its chip; a blank keyword has none', () => {
    expect(chipsFromFilters({ price_min: 0 }).map((c) => c.label)).toEqual(['≥ 0 €'])
    expect(chipsFromFilters({ q: ' , ,' })).toEqual([])
    expect(chipsFromFilters({})).toEqual([])
  })

  it('removing a chip never mutates the filters it came from', () => {
    const filters = { city: 'Nancy', q: 'vue mer, piscine, cave', price_max: 1 }
    const snapshot = structuredClone(filters)
    const next = removeChip(filters, { field: 'q', label: 'Piscine', value: 'piscine' })
    expect(next.q).toBe('vue mer, cave')
    expect(filters).toEqual(snapshot)
    expect(removeChip(filters, { field: 'price_max', label: '' })).toEqual({
      city: 'Nancy',
      q: 'vue mer, piscine, cave',
    })
  })

  it('removing an unknown keyword keeps the others', () => {
    expect(removeChip({ q: 'a, b' }, { field: 'q', label: 'Z', value: 'z' }).q).toBe('a, b')
  })

  it('clearing keeps only the mode and the sort, even when unset', () => {
    expect(clearFilters({ city: 'Nancy', q: 'x' })).toEqual({ kind: undefined, sort: undefined })
    expect(paramsFromFilters(clearFilters({ city: 'Nancy' })).toString()).toBe('')
  })

  it('the drawer counts its nine fields, zero included, and nothing else', () => {
    expect(
      drawerCount({
        property_type: 'house',
        price_min: 0,
        price_max: 1,
        surface_min: 1,
        surface_max: 1,
        rooms_min: 1,
        dpe_max: 'A',
        seller_kind: 'pro',
        seen_days: 1,
        city: 'x',
        q: 'y',
        near: '1,1',
        brand: 'b',
      }),
    ).toBe(9)
    expect(drawerCount({})).toBe(0)
  })

  it('a parsed query replaces the search, keeps the sort and validates values', () => {
    expect(
      applyParsed(
        { kind: 'for_rent', sort: 'surface_desc', city: 'Old', price_max: 9 },
        { property_type: 'house', rooms_min: -1, dpe_max: 'Z', q: 'jardin', sort: 'discount' },
      ),
    ).toEqual({ property_type: 'house', q: 'jardin', kind: 'for_rent', sort: 'surface_desc' })
    // Le mode reste celui de la page quand le texte n'en dit rien, même invalide.
    expect(applyParsed({ kind: 'for_rent' }, { kind: 'boat' }).kind).toBe('for_rent')
    expect(applyParsed({}, { price_max: '250000' }).price_max).toBe(250000)
  })
})
