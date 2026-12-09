import { describe as group, expect, it } from 'vitest'
import type { ListingCard } from '../api/client'
import {
  describe,
  formatCount,
  formatDate,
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
