/// <reference types="vitest/config" />
import { fileURLToPath } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The build lands inside the Python package so `arpent-api` serves it and the
// wheel ships it (pyproject: package-data "arpent.api").
const outDir = fileURLToPath(new URL('../arpent/api/static', import.meta.url))

// In dev, Vite serves the SPA and forwards everything else to `arpent-api`.
const api = process.env.ARPENT_API_URL ?? 'http://127.0.0.1:8003'
const proxied = ['/api', '/healthz', '/readyz', '/legacy', '/static']

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // MapLibre (~1 MB) is its own lazy chunk, fetched only by the « Carte » view.
  build: { outDir, emptyOutDir: true, sourcemap: true, chunkSizeWarningLimit: 1200 },
  // MapLibre's worker (src/lib/maplibre.ts) is an ES module worker.
  worker: { format: 'es' },
  server: {
    proxy: Object.fromEntries(proxied.map((p) => [p, { target: api, changeOrigin: false }])),
  },
  test: {
    environment: 'jsdom',
    // scripts/: the diff mutation's tooling (npm run mutate:diff), in plain Node.
    include: ['src/**/*.test.{ts,tsx}', 'scripts/**/*.test.mjs'],
    setupFiles: ['./src/test/setup.ts'],
    css: false,
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/main.tsx', 'src/test/**', '**/*.test.*'],
      reporter: ['text', 'lcov', 'json-summary'],
      // Floor below the measured level (~91 % lines) so a PR can only add
      // untested code at the margin, not wholesale.
      thresholds: { lines: 80, branches: 75, functions: 80, statements: 80 },
    },
  },
})
