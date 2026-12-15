import { describe, expect, it } from 'vitest'
import type { Environs, ListingFull, NearbyCategory, RiskLine } from '../../api/client'
import { makeCard, makeEnvirons } from '../../test/utils'
import { edges, MIN_RISK_FAMILIES, POINTS_PER_PERCENT, profile, reach, vertex } from './profile'

const ad = (extra: Partial<ListingFull> = {}): ListingFull => ({ ...makeCard('a1'), ...extra })

const place = (
  key: string,
  label: string,
  radius_m: number,
  distances: number[],
  count = distances.length,
): NearbyCategory => ({
  key,
  label,
  radius_m,
  count,
  nearest: distances.map((distance_m, i) => ({ name: `${label} ${i}`, distance_m })),
})

const risk = (kind: string, status: RiskLine['status']): RiskLine => ({
  kind,
  label: `Famille ${kind.toUpperCase()}`,
  scope: 'commune',
  status,
  details: [],
})

const around = (extra: Partial<Environs> = {}) => makeEnvirons('a1', extra)

/** One axis of the profile, by its key. */
function axis(key: string, listing: ListingFull, environs?: Environs) {
  const found = profile(listing, environs).find((a) => a.key === key)
  if (!found) throw new Error(`no axis ${key}`)
  return found
}

const market = (decote_pct: number | null, extra: Record<string, unknown> = {}) =>
  ad({ market: { decote_pct, confidence: 'high', market: { n_sales: 37 }, ...extra } })

describe('profile', () => {
  it('always answers the same eight axes, in the radar’s order', () => {
    const axes = profile(ad(), around())
    expect(axes.map((a) => [a.key, a.label])).toEqual([
      ['price', 'Prix'],
      ['confidence', 'Fiabilité'],
      ['energy', 'Énergie'],
      ['risks', 'Risques'],
      ['transports', 'Transports'],
      ['schools', 'Écoles'],
      ['shops', 'Commerces'],
      ['health', 'Santé'],
    ])
  })

  it('states the rule behind each note', () => {
    expect(profile(ad()).map((a) => a.rule)).toEqual([
      '50 au prix du marché, 2,5 points par pour cent d’écart : 100 à partir de 20 % dessous, 0 à partir de 20 % dessus.',
      'La confiance de l’estimation de marché (nombre de références, dispersion de leurs prix, ressemblance avec le bien) : haute 100, moyenne 60, faible 25.',
      'L’étiquette DPE de l’annonce, à pas égaux : A 100, B 83, C 67, D 50, E 33, F 17, G 0.',
      'La part des familles de risques Géorisques qui ne sont pas « à regarder », parmi celles qui ont répondu (trois au moins).',
      'Le meilleur des modes : chacun vaut 100 à la porte et 0 à la limite de son rayon de recherche, en ligne droite (gare 3 km, métro et tramway 1 km, bus 500 m) ; un tramway compte pour 85 %, un bus pour 60 %.',
      'La moyenne des quatre niveaux (maternelle, primaire, collège, lycée) : chacun vaut 100 à la porte et 0 à la limite de son rayon de recherche, en ligne droite (1,5 km, 1,5 km, 2 km, 3 km) ; un niveau absent vaut 0.',
      'La moyenne du supermarché et de la boulangerie les plus proches : chacun vaut 100 à la porte et 0 à la limite de son rayon de recherche, en ligne droite (1 km) ; un absent vaut 0.',
      'La moyenne du médecin et de la pharmacie les plus proches : chacun vaut 100 à la porte et 0 à la limite de son rayon de recherche, en ligne droite (1 km) ; un absent vaut 0.',
    ])
  })

  it('scores nothing it has no data for: null, never 0 nor 50', () => {
    const axes = profile(ad({ dpe: null }))
    expect(axes.map((a) => a.score)).toEqual([null, null, null, null, null, null, null, null])
    expect(axes.map((a) => a.basis)).toEqual([
      'pas de comparaison avec le marché pour cette annonce',
      'pas d’estimation de marché à qualifier',
      'DPE non renseigné dans l’annonce',
      'risques et lieux à proximité indisponibles pour le moment',
      'risques et lieux à proximité indisponibles pour le moment',
      'risques et lieux à proximité indisponibles pour le moment',
      'risques et lieux à proximité indisponibles pour le moment',
      'risques et lieux à proximité indisponibles pour le moment',
    ])
  })
})

describe('price', () => {
  it('is 50 at the market price and moves 2.5 points per percent', () => {
    expect(POINTS_PER_PERCENT).toBe(2.5)
    expect(axis('price', market(0))).toMatchObject({ score: 50, basis: 'au prix du marché' })
    expect(axis('price', market(12.4))).toMatchObject({ score: 81, basis: '12 % sous le marché' })
    expect(axis('price', market(-8))).toMatchObject({
      score: 30,
      basis: '8 % au-dessus du marché',
    })
  })

  it('stops at 100 and at 0', () => {
    expect(axis('price', market(20)).score).toBe(100)
    expect(axis('price', market(45)).score).toBe(100)
    expect(axis('price', market(-20)).score).toBe(0)
    expect(axis('price', market(-60)).score).toBe(0)
  })

  it('words a gap that rounds to nothing as the market price, on either side', () => {
    expect(axis('price', market(0.4)).basis).toBe('au prix du marché')
    expect(axis('price', market(-0.4)).basis).toBe('au prix du marché')
    expect(axis('price', market(0.6)).basis).toBe('1 % sous le marché')
  })

  it('cites the local median when the estimate has one', () => {
    const listing = market(12.4, { market: { median_ppsqm: 4500 } })
    expect(axis('price', listing).basis).toMatch(
      /^12 % sous le marché, médiane locale 4\s500 €\/m²$/,
    )
  })

  it('is not scored without a market position, or without a gap', () => {
    expect(axis('price', ad({ market: null })).score).toBeNull()
    expect(axis('price', market(null)).score).toBeNull()
    expect(axis('price', ad({ market: { decote_pct: Number.NaN } })).score).toBeNull()
  })
})

describe('confidence', () => {
  it('turns the estimate’s label into a note, and names it in French', () => {
    expect(axis('confidence', market(5))).toMatchObject({
      score: 100,
      basis: 'confiance haute, 37 références',
    })
    expect(axis('confidence', market(5, { confidence: 'medium' }))).toMatchObject({
      score: 60,
      basis: 'confiance moyenne, 37 références',
    })
    expect(axis('confidence', market(5, { confidence: 'low', market: { n: 1 } }))).toMatchObject({
      score: 25,
      basis: 'confiance faible, 1 référence',
    })
  })

  it('prefers the number of sales to the size of the cohort, and does without either', () => {
    const both = market(5, { market: { n_sales: 12, n: 40 } })
    expect(axis('confidence', both).basis).toBe('confiance haute, 12 références')
    expect(axis('confidence', market(5, { market: null })).basis).toBe('confiance haute')
  })

  it('is not scored for an unknown label, nor for an estimate without a gap', () => {
    const none = { score: null, basis: 'pas d’estimation de marché à qualifier' }
    expect(axis('confidence', market(5, { confidence: 'haute' }))).toMatchObject(none)
    expect(axis('confidence', market(5, { confidence: null }))).toMatchObject(none)
    expect(axis('confidence', market(null))).toMatchObject(none)
    expect(axis('confidence', ad({ market: null }))).toMatchObject(none)
  })
})

describe('energy', () => {
  it('goes from A (100) to G (0) in equal steps', () => {
    const scores = [...'ABCDEFG'].map((dpe) => axis('energy', ad({ dpe })).score)
    expect(scores).toEqual([100, 83, 67, 50, 33, 17, 0])
  })

  it('cites the DPE, and the GES when the ad has one', () => {
    expect(axis('energy', ad({ dpe: 'C' })).basis).toBe('DPE C')
    expect(axis('energy', ad({ dpe: ' c ', ges: 'b' })).basis).toBe('DPE C, GES B')
    expect(axis('energy', ad({ dpe: 'C', ges: 'N' })).basis).toBe('DPE C')
  })

  it('is not scored without a letter from A to G', () => {
    for (const dpe of [null, undefined, '', 'N', 'AB', 'H']) {
      expect(axis('energy', ad({ dpe }))).toMatchObject({
        score: null,
        basis: 'DPE non renseigné dans l’annonce',
      })
    }
  })
})

describe('risks', () => {
  it('is the share of the families that answered without « à regarder »', () => {
    const risks = [risk('a', 'high'), risk('b', 'low'), risk('c', 'none')]
    expect(axis('risks', ad(), around({ risks }))).toMatchObject({
      score: 67,
      basis: '1 à regarder sur 3 familles : famille a',
    })
    expect(axis('risks', ad(), around({ risks: [...risks, risk('d', 'high')] }))).toMatchObject({
      score: 50,
      basis: '2 à regarder sur 4 familles : famille a, famille d',
    })
  })

  it('is 100 when nothing is flagged', () => {
    const risks = [risk('a', 'none'), risk('b', 'low'), risk('c', 'none')]
    expect(axis('risks', ad(), around({ risks }))).toMatchObject({
      score: 100,
      basis: 'rien à regarder sur 3 familles',
    })
  })

  it('leaves out the families Géorisques said nothing about, and says so', () => {
    const risks = [
      risk('a', 'high'),
      risk('b', 'low'),
      risk('c', 'none'),
      risk('d', 'error'),
      risk('e', 'unknown'),
    ]
    expect(axis('risks', ad(), around({ risks }))).toMatchObject({
      score: 67,
      basis: '1 à regarder sur 3 familles renseignées sur 5 : famille a',
    })
  })

  it('is not scored under three families answered', () => {
    expect(MIN_RISK_FAMILIES).toBe(3)
    const risks = [risk('a', 'none'), risk('b', 'none'), risk('c', 'error'), risk('d', 'unknown')]
    expect(axis('risks', ad(), around({ risks }))).toMatchObject({
      score: null,
      basis: 'Géorisques n’a répondu que pour 2 familles sur 4',
    })
    expect(axis('risks', ad(), around({ risks: [risk('a', 'error')] })).basis).toBe(
      'Géorisques n’a répondu que pour 0 famille sur 1',
    )
  })

  it('is not scored when the ad has neither position nor commune', () => {
    expect(axis('risks', ad(), around({ risks: [] }))).toMatchObject({
      score: null,
      basis: 'ni position ni commune connues pour cette annonce',
    })
  })
})

describe('reach', () => {
  it('is 100 at the door, 0 at the edge of the radius, linear in between', () => {
    expect(reach(place('k', 'Lieu', 1000, [0]))).toBe(100)
    expect(reach(place('k', 'Lieu', 1000, [250]))).toBe(75)
    expect(reach(place('k', 'Lieu', 1000, [1000]))).toBe(0)
  })

  it('reads the nearest place, the first of the list', () => {
    expect(reach(place('k', 'Lieu', 1000, [400, 900]))).toBe(60)
  })

  it('never goes under 0 for a place a little past the radius', () => {
    expect(reach(place('k', 'Lieu', 1000, [1200]))).toBe(0)
  })

  it('is 0 when the radius holds nothing, unknown when it holds places without a distance', () => {
    expect(reach(place('k', 'Lieu', 1000, []))).toBe(0)
    expect(reach(place('k', 'Lieu', 1000, [], 2))).toBeNull()
  })
})

describe('transports', () => {
  it('keeps the best mode, a bus stop and a tramway weighing less than a station', () => {
    const transports = [
      place('rail_station', 'Gare', 3000, [1500]),
      place('bus_stop', 'Arrêt de bus', 500, [50]),
      place('tram_stop', 'Tramway', 1000, [500]),
      place('metro_station', 'Métro', 1000, []),
    ]
    // 50 for the station, 0.6 × 90 = 54 for the bus, 0.85 × 50 = 42.5 for the tramway.
    expect(axis('transports', ad(), around({ transports }))).toMatchObject({
      score: 54,
      basis: expect.stringMatching(
        /^gare à 1,5\skm, arrêt de bus à 50\sm, tramway à 500\sm ; rien à portée pour : métro$/,
      ),
    })
  })

  it('weighs a tramway at 85 % and a metro in full', () => {
    const tram = [place('tram_stop', 'Tramway', 1000, [0])]
    expect(axis('transports', ad(), around({ transports: tram })).score).toBe(85)
    const metro = [place('metro_station', 'Métro', 1000, [0])]
    expect(axis('transports', ad(), around({ transports: metro })).score).toBe(100)
  })

  it('is 0, not « non noté », when OpenStreetMap answered and holds nothing in reach', () => {
    const transports = [place('rail_station', 'Gare', 3000, []), place('bus_stop', 'Bus', 500, [])]
    expect(axis('transports', ad(), around({ transports }))).toMatchObject({
      score: 0,
      basis: 'rien à portée pour : gare, bus',
    })
  })
})

describe('schools, shops and health', () => {
  it('average their categories, an absent one counting 0', () => {
    const schools = [
      place('nursery_school', 'École maternelle', 1500, [750]),
      place('high_school', 'Lycée', 3000, []),
    ]
    expect(axis('schools', ad(), around({ schools }))).toMatchObject({
      score: 25,
      basis: expect.stringMatching(/^école maternelle à 750\sm ; rien à portée pour : lycée$/),
    })
  })

  it('read each its own group of the environs', () => {
    const environs = around({
      schools: [place('s', 'Collège', 1000, [100])],
      shops: [place('b', 'Boulangerie', 1000, [200]), place('m', 'Supermarché', 1000, [600])],
      health: [place('p', 'Pharmacie', 1000, [300])],
    })
    expect(axis('schools', ad(), environs).score).toBe(90)
    expect(axis('shops', ad(), environs)).toMatchObject({
      score: 60,
      basis: expect.stringMatching(/^boulangerie à 200\sm, supermarché à 600\sm$/),
    })
    expect(axis('health', ad(), environs).score).toBe(70)
  })

  it('leave out a category whose places have no distance', () => {
    const health = [place('d', 'Médecin', 1000, [], 2), place('p', 'Pharmacie', 1000, [500])]
    expect(axis('health', ad(), around({ health }))).toMatchObject({
      score: 50,
      basis: expect.stringMatching(/^pharmacie à 500\sm$/),
    })
  })

  it('are not scored when no category has a distance', () => {
    const health = [place('d', 'Médecin', 1000, [], 2)]
    expect(axis('health', ad(), around({ health }))).toMatchObject({
      score: null,
      basis: 'des lieux à portée, mais sans distance connue',
    })
  })

  it('tell an unknown position from a source that did not answer', () => {
    const empty = { transports: [], schools: [], shops: [], health: [] }
    const silent = around({
      ...empty,
      sources: [{ name: 'overpass', ok: false, error: 'timeout' }],
    })
    const nowhere = around({
      ...empty,
      sources: [
        { name: 'rga', ok: false, error: 'annonce sans coordonnées' },
        { name: 'overpass', ok: false, error: 'annonce sans coordonnées' },
      ],
    })
    for (const key of ['transports', 'schools', 'shops', 'health']) {
      expect(axis(key, ad(), silent)).toMatchObject({
        score: null,
        basis: 'OpenStreetMap n’a pas répondu',
      })
      expect(axis(key, ad(), nowhere)).toMatchObject({
        score: null,
        basis: 'position de l’annonce inconnue',
      })
    }
    // Another source's missing coordinates say nothing about OpenStreetMap's.
    const other = around({
      ...empty,
      sources: [{ name: 'rga', ok: false, error: 'annonce sans coordonnées' }],
    })
    expect(axis('shops', ad(), other).basis).toBe('OpenStreetMap n’a pas répondu')
  })
})

describe('vertex', () => {
  const close = (point: [number, number], x: number, y: number) => {
    expect(point[0]).toBeCloseTo(x, 10)
    expect(point[1]).toBeCloseTo(y, 10)
  }

  it('puts the first axis straight up and the others clockwise', () => {
    close(vertex(0, 100, 8), 0, -1)
    close(vertex(2, 100, 8), 1, 0)
    close(vertex(4, 100, 8), 0, 1)
    close(vertex(6, 100, 8), -1, 0)
    close(vertex(1, 100, 8), Math.SQRT1_2, -Math.SQRT1_2)
  })

  it('goes as far from the centre as the note', () => {
    close(vertex(2, 50, 8), 0.5, 0)
    close(vertex(4, 25, 8), 0, 0.25)
    close(vertex(3, 0, 8), 0, 0)
  })

  it('spreads the axes over the whole turn, whatever their number', () => {
    close(vertex(1, 100, 4), 1, 0)
    close(vertex(3, 100, 6), 0, 1)
  })
})

describe('edges', () => {
  it('closes the outline through every axis when all are scored', () => {
    expect(edges([10, 20, 30, 40])).toEqual([
      { from: 0, to: 1, gap: false },
      { from: 1, to: 2, gap: false },
      { from: 2, to: 3, gap: false },
      { from: 3, to: 0, gap: false },
    ])
  })

  it('jumps over an axis without a note, and marks the jump', () => {
    expect(edges([10, null, 30, 40, null, null])).toEqual([
      { from: 0, to: 2, gap: true },
      { from: 2, to: 3, gap: false },
      { from: 3, to: 0, gap: true },
    ])
  })

  it('counts a note of 0 as a note', () => {
    expect(edges([0, 0, 0])).toEqual([
      { from: 0, to: 1, gap: false },
      { from: 1, to: 2, gap: false },
      { from: 2, to: 0, gap: false },
    ])
  })

  it('draws one line between two notes, solid when they are neighbours', () => {
    expect(edges([10, 20, null, null])).toEqual([{ from: 0, to: 1, gap: false }])
    expect(edges([10, null, null, 40])).toEqual([{ from: 3, to: 0, gap: false }])
    expect(edges([10, null, 30, null])).toEqual([{ from: 0, to: 2, gap: true }])
  })

  it('draws nothing for a lone note, or for none', () => {
    expect(edges([null, 20, null])).toEqual([])
    expect(edges([null, null])).toEqual([])
  })
})
