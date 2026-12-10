import { describe as group, expect, it } from 'vitest'
import type { ListingCard } from '../api/client'
import {
  describe,
  formatCount,
  formatDate,
  formatDistance,
  formatFullDate,
  formatMessageTime,
  formatPpsqm,
  formatPrice,
  opportunity,
  place,
  sellerLabel,
} from './format'

const nbsp = (s: string) => s.replace(/[\u202f\u00a0]/g, ' ')

function card(extra: Partial<ListingCard>): ListingCard {
  return { id: 'x', site: 'leboncoin', images: [], excerpt: '', is_new: false, ...extra }
}

group('format', () => {
  it('formats sale and rent prices like the capture', () => {
    expect(nbsp(formatPrice(234700))).toBe('234 700 €')
    expect(nbsp(formatPrice(1400, 'for_rent'))).toBe('1 400 € /mois')
    expect(formatPrice(null)).toBe('Prix non communiqué')
    expect(nbsp(formatPpsqm(4321.6) ?? '')).toBe('4 322 €/m²')
    expect(formatPpsqm(null)).toBeNull()
  })

  it('describes a flat and a car', () => {
    expect(describe(card({ property_type: 'apartment', rooms: 4, surface: 76 }))).toBe(
      'Appartement, 4 pièces, 76 m²',
    )
    expect(describe(card({ property_type: 'house', rooms: 1 }))).toBe('Maison, 1 pièce')
    expect(describe(card({}))).toBe('Bien')
    expect(
      nbsp(
        describe(
          card({ kind: 'car', brand: 'Peugeot', model: '208', year: 2019, mileage_km: 45000 }),
        ),
      ),
    ).toBe('Peugeot 208, 2019, 45 000 km')
    expect(describe(card({ kind: 'car' }))).toBe('Véhicule')
  })

  it('places, sellers, opportunity and counts', () => {
    expect(place({ city: 'La Ciotat', zipcode: '13600' })).toBe('La Ciotat (13600)')
    expect(place({ city: null, zipcode: '13600' })).toBe('13600')
    expect(place({ city: null, zipcode: null })).toBe('')
    expect(sellerLabel('private')).toBe('Particulier')
    expect(sellerLabel('pro')).toBe('Professionnel')
    expect(sellerLabel(null)).toBeNull()
    expect(opportunity(27.6)).toBe('Opportunité, 28 % sous le marché')
    expect(opportunity(3)).toBeNull()
    expect(opportunity(null)).toBeNull()
    expect(nbsp(formatCount(1234, 'bien', 'biens'))).toBe('1 234 biens')
    expect(formatCount(1, 'bien', 'biens')).toBe('1 bien')
    expect(formatDate(0)).toBe('')
    expect(formatDate(1_700_000_000)).toMatch(/2023/)
  })
})

group('formatMessageTime', () => {
  // Local times, whatever the machine's zone.
  const at = (y: number, mo: number, d: number, h: number, mi: number) =>
    new Date(y, mo - 1, d, h, mi).getTime() / 1000
  const now = at(2026, 12, 9, 23, 30)

  it('gives the hour alone today, the day too before, the year too further back', () => {
    expect(formatMessageTime(at(2026, 12, 9, 23, 14), now)).toBe('23:14')
    expect(formatMessageTime(at(2026, 12, 9, 8, 5), now)).toBe('08:05')
    expect(formatMessageTime(at(2026, 12, 8, 23, 59), now)).toBe('8 déc., 23:59')
    expect(formatMessageTime(at(2025, 3, 1, 9, 0), now)).toBe('1 mars 2025, 09:00')
  })

  it('spells the full date for a tooltip', () => {
    expect(formatFullDate(at(2026, 12, 9, 23, 14))).toBe('mercredi 9 décembre 2026 à 23:14:00')
  })
})

group('formatDistance', () => {
  it('says metres under a kilometre, kilometres with one decimal above', () => {
    expect(nbsp(formatDistance(152))).toBe('152 m')
    expect(nbsp(formatDistance(999))).toBe('999 m')
    expect(nbsp(formatDistance(1000))).toBe('1 km')
    expect(nbsp(formatDistance(2440))).toBe('2,4 km')
  })
})
