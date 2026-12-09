import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

/**
 * The specialists’ model of « L’Agent général », end to end: its conversation offers the
 * choice with a relative price, the answer is written with the model chosen, and the choice
 * is still there after a reload. The scripted model (e2e/server.py) plays the general agent
 * and the specialists it consults.
 */
test('the specialists run on the model chosen for the conversation, and it is kept', async ({
  page,
}) => {
  const agents: { id: string; consults: boolean }[] = await (
    await page.request.get('/api/v1/agents')
  ).json()
  const general = agents.find((a) => a.consults)
  expect(general).toBeDefined()
  await page.goto(`/chat?agent=${general?.id}`)

  const choice = page.getByLabel('Modèle des spécialistes')
  await expect(choice.locator('option')).toHaveText([
    'Comme l’agent général',
    'Rapide · $',
    'Approfondi · $$$',
  ])
  await choice.selectOption('demo/approfondi')

  await page.getByLabel('Votre message').fill('Ce terrain à Fessy : risques ?')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page).toHaveURL(/\/chat\/[a-f0-9]{32}$/)
  await expect(page.getByText('En bref')).toBeVisible()

  // The conversation stores its choice: a reload shows it again.
  await page.reload()
  await expect(page.getByLabel('Modèle des spécialistes')).toHaveValue('demo/approfondi')

  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})
