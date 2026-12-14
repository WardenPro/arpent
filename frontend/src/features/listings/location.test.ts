import { describe, expect, it } from 'vitest'
import type { MapPoi } from '../../api/client'
import { boxAround, nearest, pinName, SCHOOLS_SHOWN } from './location'

const poi = (kind: MapPoi['kind'], name: string, lat: number, lng: number, extra = {}): MapPoi => ({
  kind,
  name,
  lat,
  lng,
  levels: [],
  ...extra,
})

describe('location', () => {
  it('asks for a box about 8 km each way around the ad', () => {
    const [w, s, e, n] = boxAround(48, 2)
    expect([w, s, e, n].map((v) => Number(v.toFixed(2)))).toEqual([1.9, 47.93, 2.1, 48.07])
  })

  it('keeps the nearest station and the nearest schools, nearest first', () => {
    const found = nearest(
      [
        poi('school', 'Loin', 48.03, 2),
        poi('station', 'Gare du bout', 48.05, 2),
        poi('school', 'Proche', 48.001, 2),
        poi('station', 'Gare du coin', 48.01, 2),
        poi('school', 'Moyenne', 48.01, 2),
        poi('school', 'Très loin', 48.06, 2),
      ],
      48,
      2,
    )
    expect(found.station?.name).toBe('Gare du coin')
    expect(Math.round(found.station!.distance_m)).toBe(1112)
    expect(found.schools.map((s) => s.name)).toEqual(['Proche', 'Moyenne', 'Loin'])
    expect(found.schools).toHaveLength(SCHOOLS_SHOWN)
  })

  it('finds no station where the box holds none', () => {
    expect(nearest([poi('school', 'Seule', 48, 2)], 48, 2)).toEqual({
      station: null,
      schools: [expect.objectContaining({ name: 'Seule', distance_m: 0 })],
    })
  })

  it('names a pin by what the place is', () => {
    expect(pinName(poi('station', 'x', 0, 0))).toBe('Gare')
    expect(pinName(poi('school', 'x', 0, 0, { levels: ['college'] }))).toBe('Collège')
    expect(pinName(poi('school', 'x', 0, 0, { levels: ['lycee'] }))).toBe('Lycée')
    expect(pinName(poi('school', 'x', 0, 0, { levels: ['maternelle', 'college'] }))).toBe('École')
    expect(pinName(poi('school', 'x', 0, 0))).toBe('École')
  })
})
