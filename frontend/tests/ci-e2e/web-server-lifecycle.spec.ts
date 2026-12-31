import { expect, test } from '@playwright/test'

// Also driven by scripts/test-playwright-server.mjs to verify process teardown.
test('managed Vite serves the app and transforms its entry module', async ({ request }) => {
  const page = await request.get('/login')
  expect(page.status()).toBe(200)
  expect(await page.text()).toContain('/src/main.tsx')
  const entry = await request.get('/src/main.tsx')
  expect(entry.status()).toBe(200)
  expect(entry.headers()['content-type']).toContain('javascript')
})
