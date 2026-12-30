import { defineConfig } from '@playwright/test'
import base from './playwright.ci.config'

// A bounded, required lane for the December 29 fixes, on the CURRENT checkout.
// Keep these files in the broad hermetic suite too. This lane forbids retries
// and retains first-attempt evidence even when all tests pass.
export default defineConfig({
  ...base,
  testMatch: [
    'exploratory-*.spec.ts',
    'qa-mobile-failure-detail.spec.ts',
    'getting-started-journey.spec.ts',
    'settings-notifications.spec.ts',
    'test-case-similar.spec.ts',
    'test-case-http-exchanges.spec.ts',
  ],
  retries: 0,
  failOnFlakyTests: true,
  globalTimeout: 600_000,
  reporter: [
    ['line'],
    ['json', { outputFile: 'test-results/exploratory-regression/results.json' }],
    ['junit', { outputFile: 'test-results/exploratory-regression/junit.xml' }],
  ],
  outputDir: 'test-results/exploratory-regression/artifacts',
  use: { ...base.use, trace: 'retain-on-failure', screenshot: 'only-on-failure' },
  webServer: {
    ...base.webServer,
    command: 'node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 4179 --strictPort',
    url: 'http://127.0.0.1:4179/login',
    reuseExistingServer: false,
    timeout: 120_000,
  },
})
