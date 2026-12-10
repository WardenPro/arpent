import { describe, expect, it } from 'vitest'
import { poiLabel, proximityLine } from './format'
import {
  chipsFromFilters,
  drawerCount,
  filtersFromParams,
  paramsFromFilters,
  removeChip,
  SORT_LABELS,
} from './searchParams'

const nbsp = (s: string | null) => (s ?? '').replace(/[\u202f\u00a0]/g, ' ')

const P = {
  station_m: 447,
  station_name: 'Nancy-Ville',
  ecole_m: 203,
  maternelle_m: 203,
  elementaire_m: 351,
  college_m: 1250,
  lycee_m: null,
}

describe('proximity in the URL', () => {
  it('reads the distances, the level and the two sorts', () => {
    const f = filtersFromParams(
      new URLSearchParams(
        'station_max_m=800&school_max_m=500&school_level=college&sort=school_asc',
      ),
    )
    expect(f).toEqual({
      station_max_m: 800,
      school_max_m: 500,
      school_level: 'college',
      sort: 'school_asc',
    })
    expect(paramsFromFilters(f).toString()).toBe(
      'school_level=college&school_max_m=500&sort=school_asc&station_max_m=800',
    )
    expect(SORT_LABELS.station_asc).toBe('Gare proche')
  })

  it('drops a level the API does not know', () => {
    expect(filtersFromParams(new URLSearchParams('school_level=creche'))).toEqual({})
  })

  it('one chip per distance, the school chip saying its level', () => {
    const chips = chipsFromFilters({
      city: 'Nancy',
      station_max_m: 1000,
      school_max_m: 800,
      school_level: 'college',
    })
    expect(chips.map((c) => c.label)).toEqual(['Nancy', 'Gare ≤ 1 km', 'Collège ≤ 800 m'])
    expect(chipsFromFilters({ school_max_m: 1500 }).map((c) => nbsp(c.label))).toEqual([
      'École ≤ 1,5 km',
    ])
    expect(chipsFromFilters({ school_level: 'lycee' }).map((c) => c.label)).toEqual([
      'Niveau : lycée',
    ])
  })

  it('removing the school chip takes its level with it', () => {
    const filters = { station_max_m: 1000, school_max_m: 800, school_level: 'college' as const }
    const school = chipsFromFilters(filters).find((c) => c.field === 'school_max_m')!
    expect(removeChip(filters, school)).toEqual({ station_max_m: 1000 })
    const station = chipsFromFilters(filters).find((c) => c.field === 'station_max_m')!
    expect(removeChip(filters, station)).toEqual({ school_max_m: 800, school_level: 'college' })
  })

  it('the drawer counts them', () => {
    expect(drawerCount({ station_max_m: 500, school_max_m: 300, city: 'Nancy' })).toBe(2)
  })
})

describe('proximityLine', () => {
  it('« Gare 450 m · École 200 m », to the nearest 10 m', () => {
    expect(nbsp(proximityLine(P))).toBe('Gare 450 m · École 200 m')
  })

  it('the level searched for instead of the nearest école', () => {
    expect(nbsp(proximityLine(P, 'college'))).toBe('Gare 450 m · Collège 1,3 km')
    expect(nbsp(proximityLine(P, 'lycee'))).toBe('Gare 450 m')
  })

  it('nothing to say, nothing shown', () => {
    expect(proximityLine(null)).toBeNull()
    expect(proximityLine(undefined)).toBeNull()
    expect(proximityLine({ ...P, station_m: null, ecole_m: null })).toBeNull()
  })
})

describe('poiLabel', () => {
  it('names a station, a school and its levels', () => {
    expect(poiLabel({ kind: 'station', name: 'Nancy-Ville', levels: [], public: null })).toBe(
      'Gare : Nancy-Ville',
    )
    expect(
      poiLabel({
        kind: 'school',
        name: 'École Jules Ferry',
        levels: ['elementaire', 'maternelle'],
        public: false,
      }),
    ).toBe('École Jules Ferry (élémentaire, maternelle), privé')
    expect(poiLabel({ kind: 'school', name: 'Collège', levels: ['college'], public: true })).toBe(
      'Collège (collège)',
    )
  })
})
