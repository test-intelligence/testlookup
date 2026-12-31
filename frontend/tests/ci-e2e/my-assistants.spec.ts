/**
 * Admin › Account › My assistants (`/settings/my-assistants`, issue 990): a person who is no developer connects
 * ChatGPT from this page alone. A viewer opens it, finds the server address with Copy, the numbered steps for each
 * assistant, what the assistant may do, and the list of what is connected as them. While signing in from an
 * assistant is off the page says so, says who turns it on, and still shows the way with Claude Desktop.
 *
 * The API stands in. Harness: `tests/lib/rollout.ts` (fail closed, pinned clock).
 */
import { expect, test, type Page } from '@playwright/test'
import { expectMainFits } from '../lib/inPageGeometry'
import { respond, type ApiHandlers } from '../lib/production-pages'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { LAYOUT } from '../visual/production/fixtures'
import { VIEWER } from '../visual/production/fixtures-releases'

test.use({ viewport: { width: 1280, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const ROUTE = '/settings/my-assistants'
const OAUTH = '/api/v1/oauth'
const SERVER = 'https://mcp.testlookup.example.test/mcp'
const DETAILS = { server_addresses: [SERVER], scopes: ['project:read', 'project:write'], ends_after_days: 90, ends_after_unused_days: 30 }

const on: ApiHandlers = [
  [`${OAUTH}/connect-details`, () => DETAILS],
  [`${OAUTH}/grants`, () => ({ connections: [] })],
  ...LAYOUT,
]
const steps = (page: Page) => page.getByTestId('assistant-steps')

test('a viewer finds the address to paste, the steps for ChatGPT and what the assistant may do', async ({ page }) => {
  const { api, errors } = await openRollout(page, ROUTE, {
    handlers: on, user: VIEWER, ready: (p) => p.getByTestId('assistant-address').getByText(SERVER),
  })

  await expect(page.getByRole('heading', { level: 1, name: 'My assistants' })).toBeVisible()
  await expect(page.locator('[data-settings-item="my-assistants"]')).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('button', { name: 'Copy the server address' })).toBeVisible()

  const chatgpt = steps(page).getByRole('list', { name: 'Steps for ChatGPT' }).getByRole('listitem')
  await expect(chatgpt).toHaveCount(5)
  await expect(chatgpt.nth(0)).toContainText('choose the plus button, then Add custom MCP server')
  await expect(chatgpt.nth(1)).toContainText('paste the server address from step 1 as the URL and choose OAuth')
  await expect(chatgpt.nth(3)).toContainText('then choose Allow')

  await expect(page.getByTestId('assistant-scopes')).toContainText(
    "It can always: Read this project's data. When you connect you can also tick: Triage and write below the QA-lead role.",
  )
  await expect(page.getByTestId('assistant-ends')).toContainText('90 days after you allowed it, after 30 days without use')
  await expectMainFits(page, ROUTE)

  // The list of what is connected is asked for only on request.
  expect(requestsTo(api, `${OAUTH}/grants`)).toEqual([])
  await page.getByRole('button', { name: 'Show connected assistants' }).click()
  await expect(page.getByText('No assistant is connected as you.')).toBeVisible()
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('Claude Desktop gets the address of the API and a personal key, and a viewer is told they cannot own one', async ({ page }) => {
  const { api, errors } = await openRollout(page, `${ROUTE}?tab=claude-desktop`, {
    handlers: on, user: VIEWER, ready: (p) => p.getByTestId('assistant-address').getByText(SERVER),
  })

  const desktop = steps(page).getByRole('list', { name: 'Steps for Claude Desktop' }).getByRole('listitem')
  await expect(desktop).toHaveCount(4)
  // The API is reached through the page's own origin here, as behind the web server's proxy.
  await expect(desktop.nth(1).locator('code')).toHaveText(new URL(page.url()).origin)
  await expect(desktop.nth(2)).toContainText('A key from Streaming API keys does not work: it sends results and reads nothing.')
  await expect(page.getByTestId('assistant-no-keys')).toContainText('Your role cannot own API keys')
  await expectMainFits(page, ROUTE)

  await steps(page).getByRole('tab', { name: 'Claude', exact: true }).click()
  await expect(steps(page).getByRole('list', { name: 'Steps for Claude' }).getByRole('listitem')).toHaveCount(5)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('while signing in from an assistant is off, the page says so, says who turns it on, and shows no error', async ({ page }) => {
  const off = () => respond(404, { detail: 'Not Found' })
  const { api, errors } = await openRollout(page, ROUTE, {
    handlers: [[`${OAUTH}/connect-details`, off], [`${OAUTH}/grants`, off], ...LAYOUT], user: VIEWER,
    ready: (p) => p.getByTestId('assistant-sign-in-off'),
  })

  await expect(page.getByTestId('assistant-sign-in-off')).toContainText('Signing in from an assistant is turned off in this TestLookup')
  await expect(page.getByTestId('assistant-sign-in-off')).toContainText('The person who runs this TestLookup server turns it on')
  await expect(page.locator('[data-copyable-address]')).toHaveCount(0)
  await expect(steps(page).getByRole('list')).toHaveCount(0)

  await steps(page).getByRole('tab', { name: 'Claude Desktop' }).click()
  await expect(steps(page).getByRole('list', { name: 'Steps for Claude Desktop' }).getByRole('listitem')).toHaveCount(4)
  await expectMainFits(page, ROUTE)
  await networkQuiet(page, api)
  await expect(page.locator('div[style*="z-index: 9999"] [role="status"]')).toHaveCount(0)
  assertHermetic(api, errors)
})
