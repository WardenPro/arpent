import { existsSync, readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { runInNewContext } from 'node:vm'
import { expect, it } from 'vitest'

// Looked for upwards: the diff mutation runs this file from a copy, deeper in the repository.
function legacyFolder(from = import.meta.dirname) {
  const folder = join(from, 'arpent/web/static')
  if (existsSync(folder)) return folder
  if (dirname(from) === from) throw new Error('arpent/web/static not found')
  return legacyFolder(dirname(from))
}

// The original map files are classic scripts sharing a single browser scope.
// Load them together with a stand-in for the map so the test stays offline.
// `page` stands for what the scripts reach in the document; without `library`,
// MapLibre did not load.
function legacy({ library = true, page = {} } = {}) {
  const script = ['map', 'panels', 'dossier']
    .map((name) => readFileSync(join(legacyFolder(), name + '.js'), 'utf8'))
    .join('\n')
  class MapStub {
    addControl() {}
    on() {}
  }
  const maplibregl = { Map: MapStub, NavigationControl: MapStub, ScaleControl: MapStub }
  return runInNewContext(
    script + '\n;({ cellHTML, compareMetrics, state, withPpsqm, listingHTML })',
    {
      ...(library ? { maplibregl } : {}),
      document: {
        documentElement: { dataset: {} },
        body: { dataset: {}, ...page.body },
        getElementById: (id) => page[id] ?? { addEventListener() {} },
        querySelectorAll: () => [],
      },
      window: { matchMedia: () => ({ addEventListener() {} }) },
      localStorage: { getItem: () => null },
      getComputedStyle: () => ({ getPropertyValue: () => '' }),
    },
  )
}

it('keeps mileage and model year out of a rental cell and its comparison', () => {
  const { cellHTML, compareMetrics, state } = legacy()
  const d = {
    kind: 'for_rent',
    source: 'listings',
    cell: { commune: 'Annecy', n: 8, median_price: 685, median_surface: 40, median_ppsqm: 17 },
    listings: [],
  }
  const html = cellHTML(8, '123', d)
  expect(html).toContain('685 €')
  expect(html).toContain('40 m²')
  expect(html).toContain('17 €/m²')
  expect(html).not.toMatch(/kilométrage|année médiane| km/i)
  state.compare = [{ source: d.source, d }]
  expect(
    compareMetrics()
      .map((m) => m.label)
      .join(' '),
  ).not.toMatch(/kilométrage|année médiane/i)
})

it('preserves the warning instead of rebuilding a unit price from the viager amount', () => {
  const { withPpsqm, listingHTML } = legacy()
  const listing = withPpsqm({
    kind: 'for_sale',
    price: 50000,
    surface: 126,
    price_warning: 'Viager',
  })
  expect(listing.price_per_sqm).toBeUndefined()
  expect(listingHTML({ listing })).toContain('Viager · prix non comparable')
  expect(withPpsqm({ kind: 'for_rent', price: 750, surface: 50 }).price_per_sqm).toBe(15)
})

it('loads without MapLibre, and says so on the page', () => {
  const classes = []
  const notice = { hidden: true }
  const page = { body: { classList: { add: (name) => classes.push(name) } }, nomap: notice }

  const { cellHTML } = legacy({ library: false, page })

  expect(classes).toEqual(['nomap'])
  expect(notice.hidden).toBe(false)
  expect(cellHTML).toBeTypeOf('function')
})

it('leaves the notice hidden when MapLibre is there', () => {
  const classes = []
  const notice = { hidden: true }
  const page = { body: { classList: { add: (name) => classes.push(name) } }, nomap: notice }

  legacy({ page })

  expect(classes).toEqual([])
  expect(notice.hidden).toBe(true)
})
