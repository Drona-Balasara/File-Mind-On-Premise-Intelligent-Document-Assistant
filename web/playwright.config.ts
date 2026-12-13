import { defineConfig } from '@playwright/test'

// The end-to-end test. scripts/e2e.py starts the server, a worker and this app first, then
// runs it with npm run e2e; it reads where they are from E2E_* variables.
export default defineConfig({
  testDir: 'e2e',
  testMatch: '*.e2e.ts', // not *.test.ts: those are Vitest's
  timeout: 120_000,
  reporter: 'list',
  use: {
    baseURL: process.env.E2E_BASE_URL,
    channel: process.env.E2E_CHANNEL || undefined, // msedge: the installed Edge; unset: Playwright's Chromium
    trace: 'retain-on-failure',
  },
})
