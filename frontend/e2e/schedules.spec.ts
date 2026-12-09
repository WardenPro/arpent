import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

/**
 * Agents planifiés: a question made to recur on the agents page, paused, and
 * deleted. The worker that answers due occurrences is not part of the demo
 * stack, so this checks the page, its rules and the API it talks to.
 */
test('a scheduled question is made, paused and deleted, and the page is accessible', async ({
  page,
}, info) => {
  // Projects run in parallel on one demo account: a question of its own.
  const question = `Point hebdomadaire ${info.project.name} ${Date.now()}`
  await page.goto('/agents')
  await page.getByRole('button', { name: 'Nouvelle planification' }).click()
  const dialog = page.getByRole('dialog', { name: 'Nouvelle planification' })
  await dialog.getByLabel('Question').fill(question)
  await dialog.getByLabel('Mercredi').check()
  await dialog.getByRole('button', { name: 'Planifier' }).click()
  await expect(dialog).toBeHidden()

  const card = page.getByRole('listitem').filter({ hasText: question })
  await expect(card.getByText('Lundi, mercredi à 08:00 (Europe/Paris)')).toBeVisible()
  await expect(card.getByText('Active')).toBeVisible()
  await expect(card.getByText(/Prochain passage/)).toBeVisible()
  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])

  await card.getByRole('button', { name: 'Mettre en pause' }).click()
  await expect(card.getByText('En pause')).toBeVisible()
  await expect(card.getByText('Aucun passage prévu.')).toBeVisible()

  await card.getByRole('button', { name: 'Voir les réponses' }).click()
  await expect(card.getByText('Pas encore de réponse.')).toBeVisible()

  page.once('dialog', (d) => void d.accept())
  await card.getByRole('button', { name: 'Supprimer' }).click()
  await expect(page.getByText(question)).toHaveCount(0)
})
