import { defineConfig, devices } from '@playwright/test'

import { STATE } from './e2e/demo'

/**
 * End-to-end tests against the real `arpent-api` serving the built SPA over the
 * demo world (../e2e/server.py) — no mocks between the browser and SQL.
 * `npm run build` must have run first (`npm run e2e` does both).
 */
const port = Number(process.env.E2E_PORT ?? 8010)
const python = process.env.ARPENT_E2E_PYTHON ?? '../.venv/bin/python'
// A preinstalled browser (e.g. /opt/pw-browsers/chromium) instead of `playwright install`.
const executablePath = process.env.PW_CHROMIUM_PATH || undefined

export default defineConfig({
  testDir: './e2e',
  // The README's pictures have their own config (playwright.screenshots.config.ts).
  testIgnore: /screenshots\//,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['github'], ['html', { open: 'never' }]] : 'list',
  // One platform renders the reference snapshots, the GitHub runner; other
  // machines would differ by font hinting alone. Regenerate there, with the
  // workflow that commits them to the branch (visual-snapshots.yml):
  // `gh api -X POST repos/WardenPro/arpent/actions/workflows/visual-snapshots.yml/dispatches -f ref=<branch>`
  snapshotPathTemplate: '{testDir}/__snapshots__/{testFilePath}/{projectName}/{arg}{ext}',
  expect: { toHaveScreenshot: { maxDiffPixelRatio: 0.01, animations: 'disabled' } },
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    locale: 'fr-FR',
    timezoneId: 'Europe/Paris',
    trace: 'off',
    launchOptions: { executablePath },
  },
  // `setup` signs in once (e2e/auth.setup.ts); the others reuse its cookie.
  projects: [
    { name: 'setup', testMatch: /auth\.setup\.ts/ },
    {
      name: 'desktop',
      dependencies: ['setup'],
      use: {
        ...devices['Desktop Chrome'],
        viewport: { width: 1440, height: 900 },
        storageState: STATE,
      },
    },
    {
      name: 'mobile',
      dependencies: ['setup'],
      use: { ...devices['Pixel 7'], storageState: STATE },
    },
  ],
  webServer: {
    command: `${python} ../e2e/server.py --port ${port}`,
    url: `http://127.0.0.1:${port}/healthz`,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
  },
})
