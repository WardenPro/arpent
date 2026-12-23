import AxeBuilder from '@axe-core/playwright'
import { expect, test } from './base'
import { openAgent } from './agents'

/**
 * Lot 7: the provided agents, a personal one, and a chat with it. The
 * scripted model (e2e/server.py) always calls search_cache first: an agent
 * that was not given that tool sees the server refuse it.
 */
test('provided agents are listed and the page is accessible', async ({ page }) => {
  await page.goto('/agents')
  const provided = page.getByRole('region', { name: 'Fournis avec le site' })
  await expect(provided.getByRole('listitem')).toHaveCount(8)
  await expect(provided.getByText("L'Analyste foncier")).toBeVisible()
  await expect(provided.getByRole('button', { name: /Modifier/ })).toHaveCount(0)
  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('the general agent consults specialists and says who said what', async ({ page }) => {
  await page.goto('/agents')
  await openAgent(page, "L'Agent général")
  await page.getByRole('link', { name: "Discuter avec L'Agent général" }).click()
  await expect(page.getByText("avec L'Agent général")).toBeVisible()
  await page.getByLabel('Votre message').fill('Un appartement vue mer à La Ciotat ?')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page.getByText('Points clés par agent')).toBeVisible()
  await expect(page.getByText(/Le Clerc de contexte/).first()).toBeVisible()
  await expect(page.getByText(/L'Investisseur locatif/).first()).toBeVisible()

  // The server's own account of who was asked, and it is still there after a reload.
  await page.reload()
  const asked = page.getByRole('region', { name: 'Spécialistes consultés' })
  await expect(asked.getByText('2 spécialistes consultés')).toBeVisible()
  await expect(asked.getByRole('listitem')).toHaveCount(2)
  await asked.getByText('Le Clerc de contexte').click()
  await expect(asked.getByText(/Que sait-on du marché des appartements/)).toBeVisible()
  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('without a choice the general agent answers, and the assistant alone stays a choice', async ({
  page,
}) => {
  await page.goto('/')
  const picker = page.getByLabel('Choisir un agent')
  await expect(picker.locator('option').first()).toHaveText("L'Agent général")
  await expect(picker.locator('option').last()).toHaveText('Assistant seul, sans spécialistes')
  await page.goto('/chat')
  await expect(page.getByText("avec L'Agent général")).toBeVisible()
  await expect(page.getByLabel('Modèle des spécialistes')).toBeVisible()
})

test('create an agent, chat with it, its tool list holds, delete it', async ({ page }, info) => {
  // Projects run in parallel on one demo account: a name of its own.
  const name = `Contexte ${info.project.name} ${Date.now()}`
  await page.goto('/agents')
  await page.getByRole('button', { name: 'Nouvel agent' }).click()
  const dialog = page.getByRole('dialog', { name: 'Nouvel agent' })
  await dialog.getByLabel('Nom').fill(name)
  await dialog.getByLabel('Instructions').fill('Tu ne donnes que le contexte des communes.')
  await dialog.getByLabel('dossier').check()
  await dialog.getByRole('button', { name: 'Enregistrer' }).click()
  await expect(dialog).toBeHidden()

  await openAgent(page, name)
  await expect(page.getByRole('article', { name })).toContainText('Dossier d’un lieu')
  await page.getByRole('link', { name: `Discuter avec ${name}` }).click()
  await expect(page).toHaveURL(/\/chat\?agent=[a-f0-9]{32}$/)
  await expect(page.getByText(`avec ${name}`)).toBeVisible()
  await page.getByLabel('Votre message').fill('Des appartements vue mer à La Ciotat ?')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page).toHaveURL(/\/chat\/[a-f0-9]{32}$/)
  await expect(page.getByText(/6 appartements avec vue mer/)).toBeVisible()
  // search_cache was not among its tools: the server refused it.
  await page.getByText('2 appels d’outil').click()
  await expect(page.locator('details li', { hasText: 'search_cache' })).toContainText('échec')
  await expect(page.getByText(`avec ${name}`)).toBeVisible()

  await page.goto('/agents')
  await openAgent(page, name)
  page.once('dialog', (d) => void d.accept())
  await page.getByRole('button', { name: `Supprimer ${name}` }).click()
  await expect(page.getByRole('button', { name, exact: true })).toHaveCount(0)
})
