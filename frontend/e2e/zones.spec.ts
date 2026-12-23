import AxeBuilder from '@axe-core/playwright'
import type { Locator, Page } from '@playwright/test'
import { expect, test } from './base'

/**
 * The explorer's map view on the demo world: Nancy's four cadastral sections
 * painted once zoomed in, « Zones comparables » filled from clicks on the
 * map, and the « Fiche bâtiment » of a right click. The open sources behind
 * them (cadastre, PLU, RNB, BDNB, ADEME, OpenStreetMap) are answered by the
 * demo server (demo_world.patch_open_data): no network.
 */

const NANCY = { lat: 48.6921, lng: 6.1844 }
/** demo_world's grid of sales: ten rows north, ten columns east, a quadrant to a section. */
const STEP = { lat: 0.0009, lng: 0.0012 }

type Section = 'AB' | 'AC' | 'AD' | 'AE'
type Place = { south: number; north: number; west: number; east: number }

/** A demo section's box: AB south-west, AC south-east, AD north-west, AE north-east. */
function boundsOf(section: Section): Place {
  const north = section === 'AD' || section === 'AE'
  const east = section === 'AC' || section === 'AE'
  // Rows 0–4 are south of the centre (offsets −5…−1), 5–9 north (0…4); half a step around.
  const [s, n] = north ? [-0.5, 4.5] : [-5.5, -0.5]
  const [w, e] = east ? [-0.5, 4.5] : [-5.5, -0.5]
  return {
    south: NANCY.lat + s * STEP.lat,
    north: NANCY.lat + n * STEP.lat,
    west: NANCY.lng + w * STEP.lng,
    east: NANCY.lng + e * STEP.lng,
  }
}

const around = ({ lat, lng }: { lat: number; lng: number }, d = 0.0004): Place => ({
  south: lat - d,
  north: lat + d,
  west: lng - d,
  east: lng + d,
})

/**
 * A point of the screen inside `place` where the map itself takes the click:
 * not under the floating bars, the legend or a panel (a phone has little map
 * left between them). Read from the box the map shows (`data-bbox`).
 */
async function clearPoint(page: Page, map: Locator, place: Place) {
  const [w, s, e, n] = (await map.getAttribute('data-bbox'))!.split(',').map(Number)
  const box = (await map.boundingBox())!
  const candidates: { x: number; y: number }[] = []
  for (const fy of [0.5, 0.3, 0.7, 0.15, 0.85])
    for (const fx of [0.5, 0.3, 0.7, 0.15, 0.85]) {
      const lat = place.north - fy * (place.north - place.south)
      const lng = place.west + fx * (place.east - place.west)
      candidates.push({
        x: box.x + ((lng - w!) / (e! - w!)) * box.width,
        y: box.y + ((n! - lat) / (n! - s!)) * box.height,
      })
    }
  const found = await page.evaluate(
    (points) =>
      points.find((p) =>
        document.elementFromPoint(p.x, p.y)?.classList.contains('maplibregl-canvas'),
      ) ?? null,
    candidates,
  )
  if (!found) throw new Error('no clear point of the map inside the place')
  return found
}

/** Zooms out by whole steps, each one left to settle. */
async function zoomOut(page: Page, map: Locator, steps: number) {
  const button = page.getByRole('button', { name: 'Dézoomer', exact: true })
  for (let i = 0; i < steps; i++) {
    const before = (await map.getAttribute('data-zoom'))!
    await button.click()
    await expect(map).not.toHaveAttribute('data-zoom', before)
  }
}

/** The map view framed on Nancy's ads, the pins put away: the clicks are for the land. */
async function nancy(page: Page) {
  await page.goto('/annonces?city=Nancy&vue=carte')
  const map = page.getByTestId('results-map')
  // The first box is flown to once the map has drawn: wait for the end of the flight.
  await expect(map).toHaveAttribute('data-framed', 'true', { timeout: 15_000 })
  await expect(map).toHaveAttribute('data-pinned', /^[1-9]/)
  await page.getByRole('button', { name: 'Calques' }).click()
  await page.getByRole('checkbox', { name: 'Annonces' }).uncheck()
  await page.getByRole('button', { name: 'Calques' }).click()
  await expect(map).toHaveAttribute('data-markers', '0')
  return map
}

test('the section map is served from the cadastre built with DVF', async ({ page }) => {
  const res = await page.request.get('/api/v1/map/sections?bbox=6.17,48.68,6.20,48.70')
  expect(res.ok()).toBe(true)
  const body = await res.json()
  expect(body.available).toBe(true)
  expect(body.too_wide).toBe(false)
  expect(body.features.map((f: { id: string }) => f.id).sort()).toEqual([
    '54395000AB',
    '54395000AC',
    '54395000AD',
    '54395000AE',
  ])
  expect(body.features[0].properties).toMatchObject({ commune: 'Nancy', sales: 25 })
  expect(body.breaks.length).toBeGreaterThan(0)
  const wide = await (await page.request.get('/api/v1/map/sections?bbox=0,40,8,50')).json()
  expect(wide).toMatchObject({ too_wide: true, features: [] })
})

test('zoomed in, the sections are painted; two clicked on are compared', async ({ page }) => {
  const map = await nancy(page)
  await expect(map).toHaveAttribute('data-prices', 'section', { timeout: 15_000 })
  const legend = page.getByRole('region', { name: 'Légende des prix' })
  await expect(legend).toContainText(/par section/i)
  await expect(legend).toContainText(/€\/m² · 100 ventes · 4 sections/)
  await expect(map).toHaveAttribute('data-drawn-cells', /^[1-9]/)

  for (const section of ['AB', 'AE'] as const) {
    const at = await clearPoint(page, map, boundsOf(section))
    await page.mouse.click(at.x, at.y)
    const card = page.getByRole('region', { name: `Zone : Nancy · section ${section}` })
    await expect(card).toContainText(/Section.*Médiane [\d\s]+ €\/m²/)
    await card.getByRole('button', { name: 'Comparer' }).click()
    await expect(card).toBeHidden()
  }

  const panel = page.getByRole('region', { name: 'Zones comparables' })
  const zones = panel.getByRole('list', { name: 'Zones comparées' }).getByRole('listitem')
  await expect(zones).toHaveCount(2)
  await expect(zones.first()).toContainText('Nancy · section AB (réf.)')
  await expect(zones.last()).toContainText('Nancy · section AE')
  await expect(page.getByRole('button', { name: '2 zones comparées' })).toBeVisible()
  await expect(panel.getByRole('tab', { name: 'Prix' })).toHaveAttribute('aria-selected', 'true')
  await expect(panel.getByTestId('price-median')).toHaveCount(2)
  const gap = panel.getByText(/% par rapport à la réf\./)
  await expect(gap).toBeVisible()
  const original = await gap.innerText()
  await panel.getByRole('tab', { name: 'Évolution' }).click()
  await expect(panel.getByTestId('evolution-line')).toHaveCount(2)

  // The other one as the reference.
  await panel.getByRole('button', { name: 'Prendre Nancy · section AE comme référence' }).click()
  await expect(zones.first()).toContainText('Nancy · section AE (réf.)')
  await panel.getByRole('tab', { name: 'Prix' }).click()
  await expect(gap).toBeVisible()
  await expect(gap).not.toHaveText(original)

  const axe = await new AxeBuilder({ page }).include('[aria-label="Zones comparables"]').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('zoomed out, the communes: Nancy → « Comparer » → the tabs with data', async ({ page }) => {
  const map = await nancy(page)
  await expect(map).toHaveAttribute('data-prices', 'section', { timeout: 15_000 })
  // Framed at most at zoom 15: four steps out is below the sections' zoom.
  await zoomOut(page, map, 4)
  await expect(map).toHaveAttribute('data-prices', 'commune')
  await expect(page.getByRole('region', { name: 'Légende des prix' })).toContainText(/par commune/i)

  const at = await clearPoint(page, map, around(NANCY))
  await page.mouse.click(at.x, at.y)
  const card = page.getByRole('region', { name: 'Zone : Nancy' })
  await expect(card).toContainText('Commune')
  await card.getByRole('button', { name: 'Comparer' }).click()

  const panel = page.getByRole('region', { name: 'Zones comparables' })
  await expect(panel.getByRole('list', { name: 'Zones comparées' })).toContainText('Nancy (réf.)')
  await expect(panel.getByRole('tabpanel')).toContainText(/2\s389 €\/m²/)
  for (const name of ['Négociation', 'Tension', 'Vacance', 'Revenus']) {
    await expect(panel.getByRole('tab', { name: `${name} (donnée non disponible)` })).toBeDisabled()
  }
  await panel.getByRole('tab', { name: 'Évolution' }).click()
  await expect(panel.getByTestId('evolution-line')).toHaveCount(1)
  await expect(panel.getByRole('tabpanel')).toContainText('+1,3 %')
  await panel.getByRole('tab', { name: 'DPE' }).click()
  await expect(panel.getByRole('tabpanel')).toContainText('20 % F+G')
  await panel.getByRole('tab', { name: 'Cadre de vie' }).click()
  await expect(panel.getByRole('tabpanel')).toContainText('53/100 · 16e sur 39')
  await panel.getByRole('tab', { name: 'Sécurité' }).click()
  await expect(panel.getByRole('tabpanel')).toContainText('moyenne 2023-2025')
  await panel.getByRole('tab', { name: 'Santé' }).click()
  await expect(panel.getByRole('tabpanel')).toContainText('CHRU Nancy Hôpital Central')
  await expect(panel.getByRole('tabpanel')).toContainText(/médecins à moins de/)
})

test('a right click → the building sheet → its section joins the comparison', async ({ page }) => {
  const map = await nancy(page)
  await expect(map).toHaveAttribute('data-prices', 'section', { timeout: 15_000 })
  const at = await clearPoint(page, map, boundsOf('AC'))
  await page.mouse.click(at.x, at.y, { button: 'right' })

  const sheet = page.getByRole('complementary', { name: 'Fiche bâtiment' })
  await expect(sheet).toContainText(/Rue Démo, 54000 Nancy/)
  await expect(sheet).toContainText('Médiane section')
  await expect(sheet).toContainText(/2\s389 €\/m²/) // the commune's median
  await expect(sheet.getByRole('definition').first()).toHaveText('8')
  await expect(sheet).toContainText('1948-1974 (1965)')
  await expect(sheet).toContainText('UB · Zone urbaine mixte')
  await expect(sheet).toContainText('3 biens (DPE)')
  const ground = sheet.getByRole('button', { name: 'Rez-de-chaussée · 2 logements' })
  await ground.click()
  await expect(sheet).toContainText('277 kWh/m²')
  await expect(sheet.getByRole('region', { name: 'Ventes de la parcelle' })).toContainText(
    /\d+ ventes?/,
  )
  await expect(
    sheet.getByRole('button', { name: /^20\d\d · \d+ ventes? · médiane/ }).first(),
  ).toHaveAttribute('aria-expanded', 'true')

  // Pinned, the sheet stays when its section joins the comparison.
  await sheet.getByRole('button', { name: 'Épingler la fiche' }).click()
  await sheet.getByRole('button', { name: 'Comparer la section' }).click()
  const panel = page.getByRole('region', { name: 'Zones comparables' })
  await expect(panel.getByRole('list', { name: 'Zones comparées' })).toContainText(
    'Nancy · section AC (réf.)',
  )
  await expect(panel.getByRole('tabpanel')).toContainText(/€\/m²/)
  await expect(sheet).toBeVisible()
  await sheet.getByRole('button', { name: 'Fermer la fiche' }).click()
  await expect(sheet).toBeHidden()
  await panel.getByRole('button', { name: 'Fermer la comparaison' }).click()
  await expect(panel).toBeHidden()
})
