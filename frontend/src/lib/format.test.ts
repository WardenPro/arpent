import { describe as group, expect, it } from 'vitest'
import type { ListingCard } from '../api/client'
import {
  describe,
  formatCount,
  formatDate,
  priceMove,
  onlineFor,
  formatDistance,
  formatFullDate,
  formatMessageTime,
  formatPpsqm,
  formatPrice,
  headline,
  confidenceLabel,
  opportunity,
  pinLabel,
  place,
  sellerLabel,
  shortFacts,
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
    expect(formatPpsqm(12.356, 'for_rent')).toBe('12,36 €/m²/mois')
  })

  it('says how a price moved, or nothing', () => {
    const plain = (m: ReturnType<typeof priceMove>) =>
      m && { ...m, amount: m.amount.replace(/\s/g, ' ') }
    expect(plain(priceMove(289_000, 274_000))).toEqual({
      amount: '−15 000 €',
      change: '−5,2 %',
      down: true,
    })
    expect(plain(priceMove(1000, 1020))).toEqual({ amount: '+20 €', change: '+2 %', down: false })
    for (const [from, to] of [
      [1000, 1000.2],
      [null, 1000],
      [1000, undefined],
      [0, 1000],
      [1000, 0],
      [1, 1000],
      [1000, 1],
    ])
      expect(priceMove(from, to)).toBeNull()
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

// Régression : les bornes de chaque format de carte.
group('format — bornes', () => {
  it('prices: zero, rounding, rent and car', () => {
    expect(nbsp(formatPrice(0))).toBe('0 €')
    expect(formatPrice(undefined)).toBe('Prix non communiqué')
    expect(nbsp(formatPrice(99999.5))).toBe('100 000 €')
    expect(nbsp(formatPrice(1234567))).toBe('1 234 567 €')
    // Seule une location est « /mois » : une vente, une voiture, un mode inconnu non.
    expect(nbsp(formatPrice(900, 'for_rent'))).toBe('900 € /mois')
    expect(nbsp(formatPrice(9000, 'car'))).toBe('9 000 €')
    expect(nbsp(formatPrice(9000, null))).toBe('9 000 €')
    expect(formatPrice(null, 'for_rent')).toBe('Prix non communiqué')
  })

  it('price per m²: zero is a value, undefined is not', () => {
    expect(nbsp(formatPpsqm(0) ?? '')).toBe('0 €/m²')
    expect(formatPpsqm(undefined)).toBeNull()
    expect(nbsp(formatPpsqm(12.49) ?? '')).toBe('12 €/m²')
    expect(nbsp(formatPpsqm(10500) ?? '')).toBe('10 500 €/m²')
  })

  it('confidenceLabel: the scoring’s labels in French, anything else as it came', () => {
    expect(confidenceLabel('high')).toBe('haute')
    expect(confidenceLabel('medium')).toBe('moyenne')
    expect(confidenceLabel('low')).toBe('faible')
    expect(confidenceLabel('haute')).toBe('haute')
    expect(confidenceLabel('constructor')).toBe('constructor')
  })

  it('opportunity: nothing under 5 %, rounded from 5 % up', () => {
    expect(opportunity(4.99)).toBeNull()
    expect(opportunity(5)).toBe('Opportunité, 5 % sous le marché')
    expect(opportunity(5.4)).toBe('Opportunité, 5 % sous le marché')
    expect(opportunity(5.5)).toBe('Opportunité, 6 % sous le marché')
    expect(opportunity(0)).toBeNull()
    expect(opportunity(-12)).toBeNull()
    expect(opportunity(undefined)).toBeNull()
    expect(opportunity(100)).toBe('Opportunité, 100 % sous le marché')
  })

  it('describe: every property type, rooms and surface edge cases', () => {
    expect(describe(card({ property_type: 'land', surface: 700 }))).toBe('Terrain, 700 m²')
    expect(describe(card({ property_type: 'parking' }))).toBe('Parking')
    expect(describe(card({ property_type: 'other', rooms: 2 }))).toBe('Autre, 2 pièces')
    expect(describe(card({ property_type: 'castle' }))).toBe('Bien')
    // 0 pièce ou 0 m² ne s'écrivent pas ; une surface décimale est arrondie.
    expect(describe(card({ property_type: 'apartment', rooms: 0, surface: 0 }))).toBe('Appartement')
    expect(describe(card({ property_type: 'apartment', surface: 62.5 }))).toBe('Appartement, 63 m²')
    expect(nbsp(describe(card({ property_type: 'house', surface: 1250 })))).toBe('Maison, 1 250 m²')
    // Une location se décrit comme une vente.
    expect(describe(card({ kind: 'for_rent', property_type: 'apartment', rooms: 2 }))).toBe(
      'Appartement, 2 pièces',
    )
  })

  it('describe: a car with partial data', () => {
    expect(describe(card({ kind: 'car', brand: 'Renault' }))).toBe('Renault')
    expect(describe(card({ kind: 'car', model: 'Clio', year: 2015 }))).toBe('Clio, 2015')
    expect(describe(card({ kind: 'car', mileage_km: 0 }))).toBe('Véhicule, 0 km')
    expect(describe(card({ kind: 'car', brand: 'Peugeot', rooms: 3, surface: 50 }))).toBe('Peugeot')
  })

  it('place: city alone, zipcode alone, neither', () => {
    expect(place({ city: 'Nancy', zipcode: null })).toBe('Nancy')
    expect(place({ city: 'Nancy' })).toBe('Nancy')
    expect(place({ zipcode: '54000' })).toBe('54000')
    expect(place({})).toBe('')
  })

  // Le repli était sur la nullité (`city ?? zipcode`) : une ville vide
  // masquait le code postal.
  it('place: an empty city falls back to the zipcode', () => {
    expect(place({ city: '', zipcode: '54000' })).toBe('54000')
    expect(place({ city: '  ', zipcode: '54000' })).toBe('54000')
  })

  it('place: an empty zipcode leaves the city alone', () => {
    expect(place({ city: 'Nancy', zipcode: '' })).toBe('Nancy')
    expect(place({ city: ' Nancy ', zipcode: ' 54000 ' })).toBe('Nancy (54000)')
    expect(place({ city: '', zipcode: '' })).toBe('')
  })

  it('counts: zero and one take the singular', () => {
    expect(formatCount(0, 'bien', 'biens')).toBe('0 bien')
    expect(formatCount(2, 'bien', 'biens')).toBe('2 biens')
    expect(sellerLabel('agency')).toBeNull()
    expect(sellerLabel(undefined)).toBeNull()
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

group('the map view’s short forms', () => {
  it('says what is sold or let', () => {
    expect(headline({ kind: 'for_sale', property_type: 'house' })).toBe('Maison à vendre')
    expect(headline({ kind: 'for_rent', property_type: 'apartment' })).toBe('Appartement à louer')
    expect(headline({ kind: 'for_sale', property_type: null })).toBe('Bien à vendre')
    expect(headline({ kind: 'car', property_type: null })).toBe('Bien')
  })

  it('gives where and how big in one line', () => {
    expect(nbsp(shortFacts({ city: 'Bordeaux', zipcode: '33200', rooms: 5, surface: 91 }))).toBe(
      'Bordeaux (33200) — 5 p. · 91 m²',
    )
    expect(shortFacts({ city: 'Nancy', zipcode: null, rooms: null, surface: 1250 })).toMatch(
      /^Nancy — 1\s250 m²$/,
    )
    expect(shortFacts({ city: null, zipcode: null, rooms: 2, surface: null })).toBe('2 p.')
    expect(shortFacts({ city: null, zipcode: null, rooms: null, surface: null })).toBe('')
  })

  it('reads a pin aloud', () => {
    const pin = {
      kind: 'for_sale',
      property_type: 'apartment',
      city: 'Nancy',
      rooms: 2,
      surface: 50,
    }
    expect(nbsp(pinLabel({ ...pin, price: 100_000 }))).toBe(
      'Appartement à vendre, Nancy — 2 p. · 50 m² — 100 000 €',
    )
    expect(pinLabel({ ...pin, city: null, rooms: null, surface: null, price: null })).toBe(
      'Appartement à vendre — Prix non communiqué',
    )
    // A rental says whether it is furnished when its ad does; a sale does not.
    const rental = { ...pin, kind: 'for_rent', rooms: null, surface: null, price: null }
    const read = (furnished?: boolean | null) => pinLabel({ ...rental, furnished })
    expect(read(true)).toBe('Appartement à louer, meublé, Nancy — Prix non communiqué')
    expect(read(false)).toBe('Appartement à louer, non meublé, Nancy — Prix non communiqué')
    expect(read(null)).toBe('Appartement à louer, Nancy — Prix non communiqué')
    expect(pinLabel({ ...pin, furnished: true, price: null })).not.toContain('meublé')
  })
})

group('onlineFor', () => {
  it('says how long, in whole days', () => {
    expect(onlineFor(34.4)).toBe('34 jours')
    expect(onlineFor(1.2)).toBe('1 jour')
    expect(onlineFor(0.3)).toBe('moins d’un jour')
    expect(onlineFor(1234)).toBe(`${new Intl.NumberFormat('fr-FR').format(1234)} jours`)
  })

  it('says nothing when unknown', () => {
    expect(onlineFor(null)).toBeNull()
    expect(onlineFor(undefined)).toBeNull()
  })
})
