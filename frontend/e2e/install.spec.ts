import { expect, test } from '@playwright/test'

/**
 * « Installer l'application » : Chrome must find the site installable (it
 * then builds a WebAPK on Android), and a phone gets a banner asking first.
 */
test('Chrome finds nothing missing to install the site', async ({ page, browserName }) => {
  test.skip(browserName !== 'chromium', 'Chrome DevTools protocol')
  await page.goto('/')
  await expect(page.getByRole('main')).toBeVisible()
  const cdp = await page.context().newCDPSession(page)
  const manifest = await cdp.send('Page.getAppManifest')
  expect(manifest.errors).toEqual([])
  const { installabilityErrors } = await cdp.send('Page.getInstallabilityErrors')
  // Playwright's contexts are private windows, where Chrome never installs:
  // that one says nothing about the site.
  const errors = installabilityErrors.map((e) => e.errorId).filter((id) => id !== 'in-incognito')
  expect(errors).toEqual([])
})

test('a phone is asked whether to install the app', async ({ page, isMobile }) => {
  test.skip(!isMobile, 'phone only')
  await page.goto('/')
  await expect(page.getByRole('main')).toBeVisible()
  const title = page.getByRole('heading', { name: /Installer l’application/ })
  await expect(title).toBeHidden()

  // What Chrome sends once its install criteria are met.
  await page.evaluate(() => {
    const event = Object.assign(new Event('beforeinstallprompt', { cancelable: true }), {
      prompt: () => Promise.resolve(),
      userChoice: Promise.resolve({ outcome: 'dismissed' }),
    })
    window.dispatchEvent(event)
  })
  await expect(title).toBeVisible()
  await page.getByRole('button', { name: 'Plus tard' }).click()
  await expect(title).toBeHidden()

  // Snoozed: the next visit stays quiet even if Chrome offers again.
  await page.reload()
  await expect(page.getByRole('main')).toBeVisible()
  await page.evaluate(() =>
    window.dispatchEvent(new Event('beforeinstallprompt', { cancelable: true })),
  )
  await expect(title).toBeHidden()
})
