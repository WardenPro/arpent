import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

/**
 * Lot 8: send a PDF, see what the assistant can read of it, join it to a
 * chat from « Analyser », and delete it. The real API extracts the text in
 * its child process; only the model is scripted.
 */
const PDF = fileURLToPath(new URL('./fixtures/compromis.pdf', import.meta.url))

test('upload a PDF, analyse it in a chat, delete it', async ({ page }, info) => {
  // Projects run in parallel on one demo account: a file name of its own.
  const name = `compromis-${info.project.name}-${Date.now()}.pdf`
  await page.goto('/documents')
  await expect(page.getByRole('heading', { name: 'Documents' })).toBeVisible()
  await page.getByLabel('Choisir un PDF').setInputFiles({
    name,
    mimeType: 'application/pdf',
    buffer: readFileSync(PDF),
  })
  // The rail's and the list's loading skeletons are statuses too: the upload's own message.
  await expect(page.getByRole('status').filter({ hasText: name })).toContainText(
    `${name} : 2 pages.`,
  )
  const row = page.getByRole('listitem').filter({ hasText: name })
  await expect(row).toContainText('2 pages')
  // Knowledge base (lot 16): kept in memory by default, shelved by its words.
  const keep = row.getByRole('switch', { name: `En mémoire : ${name}` })
  await expect(keep).toBeChecked()
  await expect(row.getByLabel(`Catégorie de ${name}`)).toHaveValue('bien')
  await keep.click()
  await expect(keep).not.toBeChecked()
  await row.getByRole('button', { name: `Écrire une note sur ${name}` }).click()
  await row.getByRole('textbox', { name: `Note sur ${name}` }).fill('compromis de la rue des Lilas')
  await row.getByRole('textbox', { name: `Note sur ${name}` }).press('Enter')
  await expect(row).toContainText('compromis de la rue des Lilas')
  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])

  await row.getByRole('link', { name: /^Analyser/ }).click()
  await expect(page).toHaveURL(/\/chat\?document=[a-f0-9]{32}$/)
  await expect(page.getByRole('list', { name: 'Documents joints' })).toContainText(name)
  await page.getByLabel('Votre message').fill('Le prix du compromis est-il correct ?')
  await page.getByRole('button', { name: 'Envoyer' }).click()
  await expect(page).toHaveURL(/\/chat\/[a-f0-9]{32}$/)
  await expect(page.getByText(/6 appartements avec vue mer/)).toBeVisible()
  // The sent message keeps its document; the composer is empty again.
  await expect(
    page.locator('li', { hasText: 'Le prix du compromis' }).getByText(name),
  ).toBeVisible()
  await expect(page.getByRole('button', { name: `Retirer ${name}` })).toHaveCount(0)

  await page.goto('/documents')
  page.once('dialog', (d) => void d.accept())
  await page.getByRole('button', { name: `Supprimer ${name}` }).click()
  await expect(page.getByRole('button', { name: `Supprimer ${name}` })).toHaveCount(0)
})

test('a file that is not a PDF is refused', async ({ page }) => {
  await page.goto('/documents')
  await page.getByLabel('Choisir un PDF').setInputFiles({
    name: 'faux.pdf',
    mimeType: 'application/pdf',
    buffer: Buffer.from('<html><script>alert(1)</script></html>'),
  })
  await expect(page.getByRole('alert')).toContainText('faux.pdf : ce fichier n')
})
