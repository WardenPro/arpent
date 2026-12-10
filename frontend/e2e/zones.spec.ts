import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

/**
 * « Zones comparables » and « Fiche bâtiment » on the demo world: Nancy's
 * four cadastral sections and its sales spread over 2021–2024. The open
 * sources behind them (cadastre, PLU, RNB, BDNB, ADEME, OpenStreetMap) are
 * answered by the demo server (demo_world.patch_open_data): no network.
 */

test.beforeEach(async ({ page }) => {
  // The basemap is someone else's server: cut it off, as map.spec does.
  await page.route(/openfreemap\.org|arcgisonline\.com/, (route) => route.abort())
})

async function nancy(page: Page) {
  await page.goto('/carte')
  // The building sheet reads the visible box, which follows the map's flight
  // to Nancy: wait for a box around the town, not one from the way there.
  const arrived = page.waitForResponse((r) => {
    if (!r.url().includes('/api/v1/map/communes')) return false
    const [w, s, e, n] = (new URL(r.url()).searchParams.get('bbox') ?? '').split(',').map(Number)
    return w! < NANCY.lng && NANCY.lng < e! && s! < NANCY.lat && NANCY.lat < n! && e! - w! < 0.5
  })
  const box = page.getByRole('textbox', { name: 'Décrire le bien' })
  await box.fill('appartement à Nancy')
  await box.press('Enter')
  await expect(page.getByRole('status').filter({ hasText: 'Carte centrée' })).toHaveText(
    'Carte centrée sur Nancy.',
    // Reading the request and geocoding it can take a while with every worker busy.
    { timeout: 15_000 },
  )
  await arrived
  await expect(page.getByRole('region', { name: 'Légende' })).toContainText('€/m²')
}

const NANCY = { lat: 48.6921, lng: 6.1844 }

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

test('a commune → « Comparer » → the tabs with data, the others greyed', async ({ page }) => {
  await nancy(page)
  await page.getByRole('button', { name: /^Nancy : \d+ annonces$/ }).click()
  const commune = page.getByRole('complementary', { name: 'Commune : Nancy' })
  await commune.getByRole('button', { name: 'Comparer' }).click()

  const panel = page.getByRole('region', { name: 'Zones comparables' })
  await expect(panel.getByRole('list', { name: 'Zones comparées' })).toContainText('Nancy (réf.)')
  await expect(panel.getByRole('tab', { name: 'Prix' })).toHaveAttribute('aria-selected', 'true')
  await expect(panel.getByRole('tabpanel')).toContainText(/2\s389 €\/m²/)
  for (const name of ['Négociation', 'Tension', 'Vacance', 'Revenus', 'Sécurité']) {
    await expect(panel.getByRole('tab', { name: `${name} (donnée non disponible)` })).toBeDisabled()
  }
  await panel.getByRole('tab', { name: 'Évolution' }).click()
  await expect(panel.getByTestId('evolution-line')).toHaveCount(1)
  await expect(panel.getByRole('tabpanel')).toContainText('+1,3 %')
  await panel.getByRole('tab', { name: 'DPE' }).click()
  await expect(panel.getByRole('tabpanel')).toContainText('20 % F+G')
  await panel.getByRole('tab', { name: 'Médecins' }).click()
  await expect(panel.getByRole('tabpanel')).toContainText(/médecins à moins de/)

  const axe = await new AxeBuilder({ page }).include('[aria-label="Zones comparables"]').analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('a right click → the building sheet → its section joins the comparison', async ({ page }) => {
  await nancy(page)
  const map = page.getByTestId('commune-map')
  const at = await map.boundingBox()
  if (!at) throw new Error('no map on the page')
  await page.mouse.click(at.x + at.width / 2, at.y + at.height / 2, { button: 'right' })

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
    /Nancy · section A[B-E] \(réf\.\)/,
  )
  await expect(panel.getByRole('tabpanel')).toContainText(/€\/m²/)
  await expect(sheet).toBeVisible()
  await panel.getByRole('button', { name: 'Fermer la comparaison' }).click()
  await sheet.getByRole('button', { name: 'Fermer la fiche' }).click()
  await expect(sheet).toBeHidden()
})
