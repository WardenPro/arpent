import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

/**
 * The detail page's « Environs »: Géorisques and the places around the ad.
 * The demo server answers both from e2e/demo_world.py — no Géorisques, no
 * Overpass, nothing leaves the machine.
 */

test('a listing shows its risks, transport, schools and services', async ({ page }) => {
  await page.goto('/annonces/demo011')
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()

  const risks = page.getByRole('region', { name: 'Risques (Géorisques)' })
  await expect(risks).toBeVisible()
  const clay = risks.getByRole('listitem').filter({ hasText: 'Retrait-gonflement des argiles' })
  await expect(clay).toContainText('Exposition moyenne')
  await expect(clay).toContainText('À regarder')
  await expect(risks.getByRole('listitem').filter({ hasText: 'Zone sismique' })).toContainText(
    '2 - FAIBLE',
  )
  await expect(
    risks.getByRole('listitem').filter({ hasText: 'Atlas des zones inondables' }),
  ).toContainText('Rien de recensé')
  await expect(risks).toContainText('Inondations et/ou Coulées de Boue (23/10/2019)')

  const transports = page.getByRole('region', { name: 'Transports à proximité' })
  await expect(transports.getByRole('list', { name: 'Gare les plus proches' })).toContainText(
    /Gare centrale\s*1,5\skm/,
  )
  await expect(
    transports.getByRole('list', { name: 'Arrêt de bus les plus proches' }).getByRole('listitem'),
  ).toHaveCount(2)

  const schools = page.getByRole('region', { name: 'Écoles à proximité' })
  await expect(schools).toContainText('École maternelle des Pins')
  await expect(schools).toContainText('Collège Marcel Pagnol')
  await expect(schools).toContainText('Lycée Victor Hugo')

  const services = page.getByRole('region', { name: 'Santé et commerces' })
  await expect(services).toContainText('Pharmacie du Port')
  await expect(services).toContainText('Boulangerie Martin')

  await expect(page.getByRole('list', { name: 'À savoir' })).toContainText('floutée')
  // The facts stored with the ad and shown now.
  await expect(page.getByText('Département', { exact: true })).toBeVisible()
  await expect(page.getByText('Code INSEE de la commune')).toBeVisible()

  const axe = await new AxeBuilder({ page }).analyze()
  expect(axe.violations, JSON.stringify(axe.violations, null, 2)).toEqual([])
})

test('a listing sums itself up in a profile of eight notes', async ({ page }) => {
  await page.goto('/annonces/demo011')
  const profile = page.getByRole('region', { name: 'Profil du bien' })
  await expect(profile).toBeVisible()
  // The drawing names every note; the list under it gives the fact behind each.
  await expect(profile.getByRole('img')).toHaveAttribute(
    'aria-label',
    /^Profil du bien, 8 axes notés sur 8 : Prix 100 sur 100, .*Risques 67 sur 100, Transports 52 sur 100, Écoles 50 sur 100, Commerces 61 sur 100, Santé 67 sur 100$/,
  )
  const notes = profile
    .getByRole('list', { name: 'Les huit notes du profil' })
    .getByRole('listitem')
  await expect(notes).toHaveCount(8)
  await expect(notes.filter({ hasText: 'Fiabilité' })).toContainText('confiance haute')
  await expect(notes.filter({ hasText: 'Risques' })).toContainText(
    '2 à regarder sur 6 familles : retrait-gonflement des argiles, arrêtés de catastrophe naturelle',
  )
  await expect(notes.filter({ hasText: 'Transports' })).toContainText(/gare à 1,5\skm/)
  await expect(profile).toContainText('pas de note globale')
  await profile.getByText('Comment ces notes sont calculées').click()
  await expect(profile).toContainText('L’étiquette DPE de l’annonce, à pas égaux')
})
