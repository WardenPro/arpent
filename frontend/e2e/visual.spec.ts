import { expect, test } from '@playwright/test'

/**
 * Regression snapshots of each built page, dark and light. Dates and the
 * DVF-derived figures are fixed by the demo world's seed; only first-seen
 * dates move with the clock, and they are masked.
 */
for (const theme of ['dark', 'light'] as const) {
  test.describe(theme, () => {
    test.beforeEach(async ({ page }) => {
      await page.addInitScript((t) => localStorage.setItem('arpent.theme', t), theme)
      // Everything in the sidebar that belongs to the demo user (favourites,
      // history, chats, alerts, the month's usage, personal agents) changes
      // as the other specs run in parallel; the snapshots show a fixed state.
      const fixed: Record<string, unknown> = {
        'me/favorites': [],
        'me/recent': [],
        'me/searches': [],
        chats: [],
        notifications: { unread: 0, items: [] },
        'me/month': {
          spent_usd: 0,
          tokens: 0,
          limit_usd: 5,
          limit_tokens: 2_000_000,
          percent: 0,
          resets_at: 1_800_000_000,
        },
      }
      for (const [path, json] of Object.entries(fixed)) {
        await page.route(`**/api/v1/${path}`, (route) =>
          route.request().method() === 'GET' ? route.fulfill({ json }) : route.continue(),
        )
      }
      await page.route('**/api/v1/agents', async (route) => {
        if (route.request().method() !== 'GET') return route.continue()
        const all: { system: boolean }[] = await (await route.fetch()).json()
        return route.fulfill({ json: all.filter((a) => a.system) })
      })
    })

    test('explorer', async ({ page }) => {
      await page.goto('/annonces?sort=discount')
      await expect(page.getByRole('article')).toHaveCount(20)
      await page.evaluate(() => document.fonts.ready)
      await expect(page).toHaveScreenshot(`explorer-${theme}.png`)
    })

    test('detail', async ({ page }) => {
      // The basemap is another site's: without it the location map is the
      // same picture on every run, the ad's pin on a plain background.
      await page.route(/openfreemap\.org|arcgisonline\.com/, (route) => route.abort())
      await page.goto('/annonces/demo011')
      await expect(page.getByRole('heading', { name: 'Marché' })).toBeVisible()
      await expect(page.getByTitle('Ce bien')).toBeVisible()
      await page.evaluate(() => document.fonts.ready)
      await expect(page).toHaveScreenshot(`detail-${theme}.png`, {
        mask: [page.getByText(/pour la (première|dernière) fois/).locator('..')],
      })
    })
  })
}
