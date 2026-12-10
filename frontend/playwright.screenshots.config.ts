import { defineConfig, devices } from '@playwright/test'

import base from './playwright.config'
import { STATE } from './e2e/demo'

/**
 * The README's pictures (`npm run screenshots` → ../docs/images/), taken on
 * the demo world like the E2E run. A fresh server of its own, on its own
 * port, and nothing else running against it: the sidebar shows exactly what
 * the script did, nothing left over by other specs.
 */
const port = Number(process.env.SCREENSHOTS_PORT ?? 8011)
const python = process.env.ARPENT_E2E_PYTHON ?? '../.venv/bin/python'

export default defineConfig({
  ...base,
  testDir: './e2e',
  testMatch: /(auth\.setup|screenshots\/.*\.spec)\.ts$/,
  testIgnore: [],
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  use: { ...base.use, baseURL: `http://127.0.0.1:${port}` },
  projects: [
    { name: 'setup', testMatch: /auth\.setup\.ts/ },
    {
      name: 'readme',
      dependencies: ['setup'],
      testMatch: /screenshots\/.*\.spec\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        viewport: { width: 1440, height: 900 },
        storageState: STATE,
      },
    },
  ],
  webServer: {
    command: `${python} ../e2e/server.py --port ${port}`,
    url: `http://127.0.0.1:${port}/healthz`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
})
