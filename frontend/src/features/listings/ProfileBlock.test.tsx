import { screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { Environs, ListingFull } from '../../api/client'
import { makeCard, makeEnvirons, renderPage, stubApi } from '../../test/utils'
import { ProfileBlock } from './ProfileBlock'

const flat: ListingFull = {
  ...makeCard('a1', {
    market: { decote_pct: 12.4, confidence: 'high', market: { median_ppsqm: 4500, n_sales: 37 } },
  }),
  ges: 'B',
}

const place = (key: string, label: string, radius_m: number, distance_m: number) => ({
  key,
  label,
  radius_m,
  count: 1,
  nearest: [{ name: label, distance_m }],
})

// Round notes on every axis of the environs: 75, 50, 25 and 100 out of 100.
const environs = makeEnvirons('a1', {
  transports: [place('rail_station', 'Gare', 3000, 750)],
  schools: [place('high_school', 'Lycée', 3000, 1500)],
  shops: [place('bakery', 'Boulangerie', 1000, 750)],
  health: [place('pharmacy', 'Pharmacie', 1000, 0)],
})

function block(listing: ListingFull = flat, answer: Environs | number = environs) {
  stubApi({
    '/api/v1/listings/a1/environs': () =>
      typeof answer === 'number' ? { status: answer, body: {} } : { body: answer },
  })
  return renderPage(<ProfileBlock listing={listing} />)
}

const radar = () => screen.findByRole('img', { name: /^Profil du bien/ })
const svg = (el: Element, selector: string) => [...el.querySelectorAll(selector)]
const attrs = (el: Element | undefined, ...names: string[]) =>
  names.map((name) => el?.getAttribute(name))

describe('ProfileBlock', () => {
  it('shows its own skeleton while the environs load', () => {
    stubApi({ '/api/v1/listings/a1/environs': () => new Promise<never>(() => {}) })
    renderPage(<ProfileBlock listing={flat} />)
    expect(screen.getByRole('status', { name: 'Chargement du profil du bien' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    expect(screen.queryByRole('heading', { name: 'Profil du bien' })).not.toBeInTheDocument()
  })

  it('lists the eight notes with the fact behind each', async () => {
    block()
    const region = await screen.findByRole('region', { name: 'Profil du bien' })
    expect(within(region).getByRole('heading', { level: 2, name: 'Profil du bien' })).toBeVisible()
    const rows = within(within(region).getByRole('list', { name: 'Les huit notes du profil' }))
      .getAllByRole('listitem')
      .map((li) => [...li.children].map((child) => child.textContent?.replace(/\s/g, ' ')))
    expect(rows).toEqual([
      ['Prix', '81/100', '12 % sous le marché, médiane locale 4 500 €/m²'],
      ['Fiabilité', '100/100', 'confiance haute, 37 références'],
      ['Énergie', '67/100', 'DPE C, GES B'],
      [
        'Risques',
        '33/100',
        '2 à regarder sur 3 familles renseignées sur 4 : retrait-gonflement des argiles, arrêtés de catastrophe naturelle',
      ],
      ['Transports', '75/100', 'gare à 750 m'],
      ['Écoles', '50/100', 'lycée à 1,5 km'],
      ['Commerces', '25/100', 'boulangerie à 750 m'],
      ['Santé', '100/100', 'pharmacie à 0 m'],
    ])
  })

  it('says what the shape means, that nothing adds up, and how each note is computed', async () => {
    block()
    const region = await screen.findByRole('region', { name: 'Profil du bien' })
    expect(region).toHaveTextContent(
      'Plus la forme est large, mieux c’est. Huit notes de natures différentes : pas de note globale. Un axe en pointillé n’est pas noté, faute de donnée.',
    )
    expect(within(region).getByText('Comment ces notes sont calculées')).toBeInTheDocument()
    const rules = svg(region, 'details dl > div').map((div) => div.textContent)
    expect(rules).toHaveLength(8)
    expect(rules[2]).toBe(
      'Énergie : L’étiquette DPE de l’annonce, à pas égaux : A 100, B 83, C 67, D 50, E 33, F 17, G 0.',
    )
  })

  it('names the radar with every note, for who cannot see it', async () => {
    block()
    expect(await radar()).toHaveAttribute(
      'aria-label',
      'Profil du bien, 8 axes notés sur 8 : Prix 81 sur 100, Fiabilité 100 sur 100, Énergie 67 sur 100, Risques 33 sur 100, Transports 75 sur 100, Écoles 50 sur 100, Commerces 25 sur 100, Santé 100 sur 100',
    )
  })

  it('draws a regular octagon: four rings, eight spokes from the centre', async () => {
    block()
    const chart = await radar()
    expect(chart).toHaveAttribute('viewBox', '0 0 360 300')
    const rings = svg(chart, '[data-ring]')
    expect(rings.map((r) => r.getAttribute('data-ring'))).toEqual(['25', '50', '75', '100'])
    expect(rings[1]).toHaveAttribute(
      'points',
      '180.0,104.0 212.5,117.5 226.0,150.0 212.5,182.5 180.0,196.0 147.5,182.5 134.0,150.0 147.5,117.5',
    )
    expect(rings[3]?.getAttribute('points')).toMatch(/^180\.0,58\.0 245\.1,84\.9 272\.0,150\.0 /)
    const spokes = svg(chart, '[data-spoke]')
    expect(spokes.map((l) => l.getAttribute('data-spoke'))).toEqual([
      'price',
      'confidence',
      'energy',
      'risks',
      'transports',
      'schools',
      'shops',
      'health',
    ])
    expect(attrs(spokes[0], 'x1', 'y1', 'x2', 'y2')).toEqual(['180', '150', '180', '58'])
    expect(attrs(spokes[2], 'x1', 'y1', 'x2', 'y2')).toEqual(['180', '150', '272', '150'])
    for (const spoke of spokes) {
      expect(spoke).not.toHaveAttribute('stroke-dasharray')
      expect(spoke).toHaveClass('stroke-line')
    }
  })

  it('prints the scale once, beside the top spoke', async () => {
    block()
    const ticks = svg(await radar(), '[data-tick]')
    expect(ticks.map((t) => [t.textContent, ...attrs(t, 'x', 'y', 'text-anchor')])).toEqual([
      ['50', '174', '107', 'end'],
      ['100', '174', '61', 'end'],
    ])
  })

  it('puts a dot on each axis at its note, and closes the outline through them', async () => {
    block()
    const chart = await radar()
    const dots = svg(chart, '[data-vertex]')
    expect(dots).toHaveLength(8)
    const where = (key: string) => {
      const dot = chart.querySelector(`[data-vertex="${key}"]`)
      return attrs(dot ?? undefined, 'cx', 'cy').map(Number)
    }
    // Centre 180,150 and 92 units for 100: 81 up, 67 right, 75 down, 25 left.
    expect(where('price')[0]).toBeCloseTo(180, 6)
    expect(where('price')[1]).toBeCloseTo(150 - 0.81 * 92, 6)
    expect(where('energy')[0]).toBeCloseTo(180 + 0.67 * 92, 6)
    expect(where('energy')[1]).toBeCloseTo(150, 6)
    expect(where('transports')[1]).toBeCloseTo(150 + 0.75 * 92, 6)
    expect(where('shops')[0]).toBeCloseTo(180 - 0.25 * 92, 6)
    expect(attrs(dots[0], 'r', 'stroke-width')).toEqual(['4', '2'])

    const edges = svg(chart, '[data-edge]')
    expect(edges.map((e) => e.getAttribute('data-edge'))).toEqual(Array(8).fill('solid'))
    expect(attrs(edges[0], 'stroke-width', 'stroke-dasharray')).toEqual(['2', null])
    expect(attrs(edges[0], 'x1', 'y1').map(Number)).toEqual(where('price'))
    expect(attrs(edges[0], 'x2', 'y2').map(Number)).toEqual(where('confidence'))
    expect(attrs(edges[7], 'x2', 'y2').map(Number)).toEqual(where('price'))

    const shape = chart.querySelector('[data-shape]')
    expect(shape?.getAttribute('points')?.split(' ')).toHaveLength(8)
    expect(shape?.getAttribute('points')).toMatch(/^180\.0,75\.5 245\.1,84\.9 241\.6,150\.0 /)
  })

  it('gives each dot a wide target that says its note and its fact', async () => {
    block()
    const titles = svg(await radar(), 'title').map((t) => t.textContent?.replace(/\s/g, ' '))
    expect(titles).toHaveLength(8)
    expect(titles[0]).toBe('Prix : 81/100, 12 % sous le marché, médiane locale 4 500 €/m²')
    expect(titles[2]).toBe('Énergie : 67/100, DPE C, GES B')
    const target = (await radar()).querySelector('title')?.parentElement
    expect(attrs(target ?? undefined, 'r', 'fill')).toEqual(['12', 'transparent'])
    expect(target?.getAttribute('cx')).toBe('180')
    expect(Number(target?.getAttribute('cy'))).toBeCloseTo(150 - 0.81 * 92, 6)
  })

  it('writes each axis’ name and note around the octagon, outside it', async () => {
    block()
    const chart = await radar()
    const label = (key: string) => {
      const text = chart.querySelector(`[data-label="${key}"]`)
      const [name, note] = svg(text!, 'tspan')
      return {
        text: [name?.textContent, note?.textContent],
        anchor: text?.getAttribute('text-anchor'),
        name: attrs(name, 'x', 'y').map(Number),
        note: attrs(note, 'x', 'y').map(Number),
      }
    }
    // 106 units from the centre: above at the top, under at the bottom, level on the sides.
    expect(label('price')).toEqual({
      text: ['Prix', '81'],
      anchor: 'middle',
      name: [180, 30],
      note: [180, 43],
    })
    expect(label('energy')).toEqual({
      text: ['Énergie', '67'],
      anchor: 'start',
      name: [286, 148],
      note: [286, 161],
    })
    expect(label('transports')).toEqual({
      text: ['Transports', '75'],
      anchor: 'middle',
      name: [180, 266],
      note: [180, 279],
    })
    expect(label('shops')).toEqual({
      text: ['Commerces', '25'],
      anchor: 'end',
      name: [74, 148],
      note: [74, 161],
    })
    const diagonal = label('confidence')
    expect(diagonal.anchor).toBe('start')
    expect(diagonal.name[0]).toBeCloseTo(180 + 106 * Math.SQRT1_2, 6)
    expect(diagonal.name[1]).toBeCloseTo(150 - 106 * Math.SQRT1_2 - 14, 6)
    const below = label('risks')
    expect(below.name[1]).toBeCloseTo(150 + 106 * Math.SQRT1_2 + 10, 6)
    expect(label('schools').anchor).toBe('end')
  })

  it('draws an axis without data apart: no dot, a dashed spoke, a dashed jump, « non noté »', async () => {
    block({ ...flat, dpe: null })
    const chart = await radar()
    expect(chart.getAttribute('aria-label')).toMatch(
      /^Profil du bien, 7 axes notés sur 8 : .*Fiabilité 100 sur 100, Énergie non noté, Risques 33 sur 100/,
    )
    expect(chart.querySelector('[data-vertex="energy"]')).toBeNull()
    expect(svg(chart, '[data-vertex]')).toHaveLength(7)
    const spoke = chart.querySelector('[data-spoke="energy"]')
    expect(spoke).toHaveAttribute('stroke-dasharray', '3 4')
    expect(spoke).toHaveClass('stroke-muted')
    expect(chart.querySelector('[data-spoke="price"]')).not.toHaveAttribute('stroke-dasharray')
    const edges = svg(chart, '[data-edge]')
    expect(edges.map((e) => e.getAttribute('data-edge'))).toEqual([
      'solid',
      'gap',
      'solid',
      'solid',
      'solid',
      'solid',
      'solid',
    ])
    expect(edges[1]).toHaveAttribute('stroke-dasharray', '2 5')
    expect(chart.querySelector('[data-label="energy"]')).toHaveTextContent('Énergienon noté')
    // The shape skips the axis: it never falls to the centre as a 0 would.
    expect(chart.querySelector('[data-shape]')?.getAttribute('points')?.split(' ')).toHaveLength(7)
    expect(chart.querySelector('[data-shape]')?.getAttribute('points')).not.toContain('180.0,150.0')
    const row = screen.getByText('Énergie', { selector: 'li > span' }).closest('li')!
    expect(row).toHaveTextContent('Énergienon notéDPE non renseigné dans l’annonce')
  })

  it('keeps the ad’s own axes when the environs fail', async () => {
    block(flat, 503)
    const chart = await radar()
    expect(chart.getAttribute('aria-label')).toMatch(/^Profil du bien, 3 axes notés sur 8 : /)
    expect(svg(chart, '[data-vertex]')).toHaveLength(3)
    expect(chart.querySelector('[data-shape]')?.getAttribute('points')?.split(' ')).toHaveLength(3)
    expect(
      screen.getAllByText('risques et lieux à proximité indisponibles pour le moment'),
    ).toHaveLength(5)
  })

  it('fills no shape under three notes: two make a line', async () => {
    block({ ...flat, dpe: null }, 503)
    const chart = await radar()
    expect(svg(chart, '[data-vertex]')).toHaveLength(2)
    expect(svg(chart, '[data-edge]')).toHaveLength(1)
    expect(chart.querySelector('[data-shape]')).toBeNull()
  })

  it('shows nothing at all when no axis can be scored', async () => {
    block({ ...flat, dpe: null, market: null }, 503)
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument())
    expect(screen.queryByRole('heading', { name: 'Profil du bien' })).not.toBeInTheDocument()
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
  })
})
