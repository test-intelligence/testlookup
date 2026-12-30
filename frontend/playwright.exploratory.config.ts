import { defineConfig } from '@playwright/test'
import base from './playwright.ci.config'

// The QA loop owns its Vite process directly. Avoid npm child-process cleanup
// hangs on Windows while keeping the same hermetic CI fixtures and browser.
export default defineConfig({
  ...base,
  retries: 0,
  failOnFlakyTests: true,
  webServer: undefined,
  use: { ...base.use, trace: 'retain-on-failure', baseURL: process.env.PLAYWRIGHT_BASE_URL || 'http://127.0.0.1:4185' },
  projects: [{
    name: 'exploratory',
    use: { ...base.projects?.[0]?.use, channel: process.env.PLAYWRIGHT_CHANNEL },
  }],
  outputDir: './test-results/exploratory',
  globalTimeout: 180_000,
})
