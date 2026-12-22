import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './base'

/**
 * Lot 9: e2e/server.py saves « La Ciotat » with its alerts on and runs one
 * real pass of the worker over the demo world: new La Ciotat ads and the
 * price drop of demo002 are notifications before the browser opens.
 */
test('the worker’s notifications are listed and the page is accessible', async ({ page }) => {
  await page.goto('/notifications')
  const list = page.getByRole('list', { name: 'Notifications' })
  await expect(list.getByText(/Baisse de prix · La Ciotat/)).toBeVisible()
  await expect(list.getByText(/^−9,1 % : .* → .* · La Ciotat$/)).toBeVisible()
  await expect(list.getByText(/Nouvelle annonce · La Ciotat/).first()).toBeVisible()
  // A favourite kept outside that search: its own news, once.
  await expect(list.getByText(/Baisse de prix · Favoris/)).toHaveCount(1)
  await expect(list.getByText(/^−4,8 % : .* → .* · Nancy$/)).toBeVisible()
  const alerts = page.getByRole('region', { name: 'Vos alertes' })
  await expect(alerts.getByLabel('Nouvelles annonces pour « La Ciotat »')).toBeChecked()
  await expect(alerts.getByLabel('Baisses de prix pour « La Ciotat »')).toBeChecked()
  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('a notification opens its ad; the e-mail switch round-trips', async ({ page }, info) => {
  await page.goto('/notifications')
  const email = page.getByLabel('Par e-mail pour « La Ciotat »')
  // Both projects share the demo account: each one leaves the switch as it found it.
  const before = await email.isChecked()
  await email.click()
  await expect(email).toBeChecked({ checked: !before })
  await expect(email).toBeEnabled()
  await page.reload()
  await expect(email).toBeChecked({ checked: !before })
  await email.click()
  await expect(email).toBeChecked({ checked: before })
  test.skip(info.project.name !== 'desktop', 'reading changes the shared unread state')
  await page
    .getByRole('list', { name: 'Notifications' })
    .getByRole('listitem')
    .filter({ hasText: 'Baisse de prix · La Ciotat' })
    .getByRole('link')
    .click()
  await expect(page).toHaveURL(/\/annonces\/demo002$/)
})

test('the favourites’ e-mail switch round-trips', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop', 'one switch per account, shared by both projects')
  await page.goto('/notifications')
  const email = page.getByLabel('Par e-mail pour vos favoris')
  await expect(email).toBeEnabled()
  await expect(email).not.toBeChecked()
  await email.click()
  await expect(email).toBeChecked()
  await page.reload()
  await expect(email).toBeChecked()
  await email.click()
  await expect(email).not.toBeChecked()
})
