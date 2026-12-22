import { expect, test } from './base'

/** Furnished or not, on the demo world: of a town's four rentals, one is furnished, two are not, one does not say. */

test('rentals filtered on furnished: label, chip, address, gone with the sales', async ({
  page,
}) => {
  await page.goto('/annonces?kind=for_rent&city=Nancy')
  const cards = page.getByRole('list', { name: 'Annonces' }).getByRole('article')
  await expect(cards).toHaveCount(4)
  await page.getByRole('button', { name: /^Filtres/ }).click()
  const dialog = page.getByRole('dialog', { name: 'Filtres' })
  // The radio itself is only for the keyboard and screen readers: its label is what one touches.
  await dialog.getByText('Non meublé', { exact: true }).click()
  await dialog.getByRole('button', { name: 'Appliquer' }).click()
  await expect(page).toHaveURL(/furnished=false/)
  await expect(cards).toHaveCount(2)
  for (const card of await cards.all())
    await expect(card.getByText('Non meublé', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retirer Non meublé' })).toBeVisible()
  await page.getByRole('button', { name: 'Vente', exact: true }).click()
  await expect(page).not.toHaveURL(/furnished/)
})

test('the map of rents counts one side of the rentals', async ({ page }) => {
  await page.goto('/carte')
  await page.getByRole('button', { name: 'Location', exact: true }).click()
  const choice = page.getByRole('group', { name: 'Meublé ou non' })
  await choice.getByRole('button', { name: 'Meublé', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Légende' })).toContainText(
    "une annonce qui ne le dit pas n'est pas comptée",
  )
  await page.getByRole('button', { name: 'Vente', exact: true }).click()
  await expect(choice).toHaveCount(0)
})

test('the map of rents is coloured by the national estimates, our ads apart, folded on a phone', async ({
  page,
}) => {
  await page.goto('/carte')
  await page.getByRole('button', { name: 'Location', exact: true }).click()
  const legend = page.getByRole('region', { name: 'Légende' })
  await expect(legend.getByRole('heading')).toContainText('Loyers estimés (€/m²/mois)')
  const source = legend.getByText(/^Carte des loyers 2025 \(ANIL\), appartement de 52 m²/)
  const sides = legend.getByText('Non meublé', { exact: true })
  if ((page.viewportSize()?.width ?? 1440) < 768) {
    await expect(source).toBeHidden()
    await expect(sides).toBeHidden()
    // The estimates leave the map as visible as before.
    expect((await legend.boundingBox())?.height).toBeLessThanOrEqual(272)
    await legend.getByText(/^Nos annonces : [\d,]+ €\/m²\/mois$/).click()
    // The choice of a side is no taller than the choices around it.
    const height = async (name: string) =>
      (await page.getByRole('group', { name, exact: true }).boundingBox())?.height
    expect(await height('Meublé ou non')).toBe(await height('Fond de carte'))
  }
  await expect(source).toContainText('non meublé')
  await expect(sides).toBeVisible()
  await page
    .getByRole('group', { name: 'Meublé ou non' })
    .getByRole('button', { name: 'Meublé', exact: true })
    .click()
  await expect(source).toContainText('meublé (non meublé +10 %)')
})
