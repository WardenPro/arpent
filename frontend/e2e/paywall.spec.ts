import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { ownAccount } from './account'
import { expect, test } from './base'

/** What an account without a subscription sees, from its first page to its last question. */
async function accessible(page: Page, part = 'body') {
  const axe = await new AxeBuilder({ page }).include(part).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
}

test('a free account: one offer price, three questions, padlocks that say why', async ({
  page: admin,
  browser,
  contextOptions,
}) => {
  await admin.goto('/')
  const page = await ownAccount(admin, browser, contextOptions, { subscribed: false })

  await page.goto('/tarifs')
  await expect(page.getByRole('region', { name: 'Gratuit' })).toContainText('Votre compte')
  await expect(page.getByRole('region', { name: 'Vos questions offertes' })).toContainText(
    '0 sur 3',
  )
  await accessible(page)

  // Its one offer price, spent on the ad it chose; the next ad says where it went.
  await page.goto('/annonces/demo016')
  await page.getByRole('button', { name: 'Voir le prix d’offre de ce bien' }).click()
  const offer = page.getByRole('region', { name: 'Prix d’offre conseillé' })
  await expect(offer.getByRole('status')).toContainText('Offre visée')
  await page.goto('/annonces/demo011')
  await expect(offer.getByRole('link', { name: 'le bien que vous avez choisi' })).toHaveAttribute(
    'href',
    '/annonces/demo016',
  )
  await accessible(page, '[aria-labelledby="offer-title"]')

  await page.goto('/documents')
  const lock = page.getByRole('region', { name: 'Faire lire vos documents à l’assistant' })
  await expect(lock.getByRole('link', { name: 'Voir l’abonnement, 5 € par mois' })).toBeVisible()
  await expect(page.getByLabel('Choisir un PDF')).toHaveCount(0)

  await page.goto('/chat')
  for (const said of ['3 questions offertes', '2 questions offertes', '1 question offerte']) {
    await expect(page.getByText(`Il vous reste ${said}.`)).toBeVisible()
    await page.getByLabel('Votre message').fill('Des appartements vue mer à La Ciotat ?')
    await page.getByRole('button', { name: 'Envoyer' }).click()
    await expect(page.getByRole('button', { name: 'Arrêter la réponse' })).toHaveCount(0)
  }
  await expect(
    page.getByRole('region', { name: 'Vos questions offertes sont utilisées' }),
  ).toBeVisible()
  await expect(page.getByLabel('Votre message')).toHaveCount(0)
  await accessible(page)
  await page.context().close()
})
