import { expect, test as setup } from '@playwright/test'
import { DEMO, STATE } from './demo'

/** Signs in once as the demo user (e2e/server.py) and shares the cookie with every spec. */

setup('sign in', async ({ page }) => {
  await page.goto('/annonces')
  await page.getByLabel('E-mail').fill(DEMO.email)
  await page.getByLabel('Mot de passe').fill(DEMO.password)
  await page.getByRole('button', { name: 'Se connecter' }).click()
  await expect(page.getByRole('heading', { name: 'Explorer les annonces' })).toBeVisible()
  await page.context().storageState({ path: STATE })
})
