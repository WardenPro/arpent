import { expect, test } from './base'

/**
 * What the browser draws itself (checkboxes, calendars, scrollbars) follows the
 * theme chosen on the site, on a system set to the other one too.
 */
for (const [theme, system] of [
  ['dark', 'light'],
  ['light', 'dark'],
] as const) {
  test(`native controls are ${theme} on a ${system} system`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: system })
    await page.addInitScript((t) => localStorage.setItem('arpent.theme', t), theme)
    await page.goto('/annonces/demo011')
    const box = page.getByRole('region', { name: 'Budget' }).getByRole('checkbox')
    await expect(box).toHaveCSS('color-scheme', theme)
    // Switched by hand, they switch too.
    await page.getByRole('button', { name: 'Déplier la barre latérale' }).click()
    await page.getByRole('button', { name: /^Passer en thème/ }).click()
    await expect(box).toHaveCSS('color-scheme', system)
  })
}
