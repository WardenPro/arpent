import { test as base, type BrowserContext } from '@playwright/test'

/**
 * The `test` every spec imports: the browser never leaves the demo server.
 *
 * The basemaps (OpenFreeMap's style, tiles and glyphs, Esri's imagery) are
 * someone else's servers: they are cut off for every page, so a run depends on
 * neither them nor the network, and maps draw on their plain fallback, the
 * same picture every time. Any other request off the demo server is cut off
 * too, and fails the test that made it: a new outside host is a decision to
 * take here, not a dependency to discover in CI.
 */
const BASEMAPS = new Set(['tiles.openfreemap.org', 'services.arcgisonline.com'])

/** The demo server's own hosts (playwright.config.ts: baseURL). */
const LOCAL = new Set(['127.0.0.1', 'localhost', '[::1]'])

const offSite = (url: URL) => url.protocol.startsWith('http') && !LOCAL.has(url.hostname)

export const test = base.extend<{ demoServerOnly: void }>({
  demoServerOnly: [
    async ({ browser, context }, use) => {
      const strays = new Set<string>()
      const cutOff = (ctx: BrowserContext) =>
        ctx.route(offSite, (route) => {
          const url = new URL(route.request().url())
          if (!BASEMAPS.has(url.hostname)) strays.add(url.origin + url.pathname)
          return route.abort('blockedbyclient')
        })
      // The contexts a spec opens itself (browser.newContext()) are held to it too.
      const opened = (ctx: BrowserContext) => void cutOff(ctx).catch(() => {})
      browser.on('context', opened)
      await cutOff(context)
      await use()
      browser.off('context', opened)
      if (strays.size)
        throw new Error(
          `The page went off the demo server (e2e/base.ts): ${[...strays].join(', ')}`,
        )
    },
    { auto: true },
  ],
})

export { expect } from '@playwright/test'
