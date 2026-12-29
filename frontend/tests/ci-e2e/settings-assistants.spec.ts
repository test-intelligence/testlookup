/**
 * Settings › Connected assistants (`/settings/assistants`): an administrator sees who connected ChatGPT, Claude or
 * another assistant, ends a connection, disables an assistant and registers one. A QA lead is refused, and the page then
 * asks the server for nothing.
 *
 * The API stands in with a small world that answers as the real one does: disabling an assistant ends its connections.
 * Harness: `tests/lib/rollout.ts` (fail closed, pinned clock).
 */
import { expect, test, type Page } from '@playwright/test'
import { expectMainFits } from '../lib/inPageGeometry'
import { respond, type ApiHandlers } from '../lib/production-pages'
import { assertHermetic, networkQuiet, openRollout, requestsTo } from '../lib/rollout'
import { LAYOUT } from '../visual/production/fixtures'
import { ADMIN } from '../visual/production/fixtures-releases'

test.use({ viewport: { width: 1280, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const ROUTE = '/settings/assistants'
const OAUTH = '/api/v1/oauth'
const PEOPLE = [
  ['Ada Lovelace', 'Checkout'], ['Priya Raman', 'Payments and refunds, European storefront'], ['Bo Ek', 'Checkout'],
]

function assistantsWorld() {
  const published = {
    id: 'c1', client_id: 'https://assistant.example/oauth/client.json', kind: 'metadata_document', host: 'assistant.example',
    name: 'Example Assistant', redirect_uris: ['https://assistant.example/callback'], refused_redirect_uris: [] as string[],
    is_active: true, is_allowed: true, created_at: '2026-09-01T09:00:00Z',
  }
  const clients = [published]
  let connections = PEOPLE.map(([full_name, project_name], n) => ({
    id: `g${n}`, user_id: `u${n}`, username: full_name.split(' ')[0].toLowerCase(), full_name, client_name: published.name,
    client_host: published.host, project_id: `p${n}`, project_name, scopes: ['project:read', 'ai'],
    resource: 'https://mcp.example.test/mcp', resource_host: 'mcp.example.test', approved_at: '2026-09-10T09:00:00Z',
    expires_at: '2026-12-09T09:00:00Z', last_used_at: n ? null : '2026-09-18T08:00:00Z', client_address: '203.0.113.7',
    user_agent: null, is_allowed: n !== 2,
  }))
  const handlers: ApiHandlers = [
    [`${OAUTH}/connections`, ({ url }) => {
      const q = (url.searchParams.get('q') ?? '').toLowerCase()
      const found = connections.filter((c) => `${c.full_name} ${c.project_name} ${c.client_name}`.toLowerCase().includes(q))
      return { connections: found, total: found.length }
    }],
    [/^\/api\/v1\/oauth\/grants\/[^/]+$/, ({ path }) => {
      connections = connections.filter(({ id }) => !path.endsWith(`/${id}`))
      return respond(204)
    }, 'DELETE'],
    [`${OAUTH}/clients`, () => ({
      clients: clients.map((c) => ({ ...c, connections: c === published ? connections.length : 0 })),
    })],
    [`${OAUTH}/clients`, () => {
      const made = {
        ...published, id: 'c2', client_id: 'testlookup-team-tool', kind: 'registered', host: null as unknown as string,
        name: 'Team tool', redirect_uris: ['https://tool.example/callback'], refused_redirect_uris: ['https://tool.example/callback'],
      }
      clients.unshift(made)
      return respond(201, { ...made, connections: 0 })
    }, 'POST'],
    [`${OAUTH}/clients/c1`, () => {
      Object.assign(published, { is_active: false, is_allowed: false })
      connections = []
      return respond(204)
    }, 'DELETE'],
    ...LAYOUT,
  ]
  return { handlers }
}

const open = (page: Page) =>
  openRollout(page, ROUTE, { handlers: assistantsWorld().handlers, user: ADMIN, ready: (p) => p.locator('[data-connection="g0"]') })

test('an administrator finds a connection and ends it', async ({ page }) => {
  const { api, errors } = await open(page)
  await expect(page.locator('[data-settings-item="assistants"]')).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('heading', { name: 'Connections (3)' })).toBeVisible()
  await expect(page.locator('[data-connection="g2"]')).toContainText('Not working: the server’s settings no longer allow it.')
  await expectMainFits(page, ROUTE)

  await page.getByRole('searchbox', { name: 'Search connections' }).fill('refunds')
  await expect(page.getByRole('heading', { name: 'Connections (1)' })).toBeVisible()
  await page.getByRole('button', { name: 'Disconnect Example Assistant for Priya Raman' }).click()
  await expectMainFits(page, ROUTE)
  expect(api.seen.filter((line) => line.startsWith('DELETE '))).toEqual([])
  await page.getByRole('button', { name: 'Disconnect', exact: true }).click()

  await expect(page.getByText('No connection matches “refunds”.')).toBeVisible()
  await expect(page.locator('[data-assistant="c1"] td').nth(2)).toHaveText('2')
  expect(api.seen.filter((line) => line.startsWith('DELETE '))).toEqual([`DELETE ${OAUTH}/grants/g1`])
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('disabling an assistant ends its connections', async ({ page }) => {
  const { api, errors } = await open(page)
  await page.getByRole('button', { name: 'Disable Example Assistant' }).click()
  await expect(page.getByText('This ends its 3 connections now')).toBeVisible()
  await page.getByRole('button', { name: 'Disable', exact: true }).click()

  await expect(page.getByText('Nobody has connected an assistant.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Enable Example Assistant' })).toBeVisible()
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('an administrator registers an assistant and gets its client ID', async ({ page }) => {
  const { api, errors } = await open(page)
  await page.getByRole('button', { name: 'Register an assistant' }).click()
  await page.getByLabel('Name').fill('Team tool')
  await page.getByLabel('Return addresses, one per line').fill('https://tool.example/callback')
  await page.getByRole('button', { name: 'Register', exact: true }).click()

  const made = page.getByRole('region', { name: 'Team tool is registered' })
  await expect(made).toContainText('testlookup-team-tool')
  await expect(made).toContainText('until it is in MCP_OAUTH_REDIRECT_URIS')
  await expect(page.locator('[data-assistant="c2"]')).toContainText('registered by an administrator')
  await expectMainFits(page, ROUTE)
  await networkQuiet(page, api)
  assertHermetic(api, errors)
})

test('while signing in from an assistant is off, the page says so and shows no error', async ({ page }) => {
  const off = () => respond(404, { detail: 'Not Found' })
  const { api, errors } = await openRollout(page, ROUTE, {
    handlers: [[`${OAUTH}/connections`, off], [`${OAUTH}/clients`, off], ...LAYOUT], user: ADMIN,
    ready: (p) => p.getByText('Signing in from an assistant is turned off'),
  })
  await networkQuiet(page, api)
  await expect(page.locator('div[style*="z-index: 9999"] [role="status"]')).toHaveCount(0)
  assertHermetic(api, errors)
})

test('a QA lead is refused, has no menu entry, and the page reads nothing', async ({ page }) => {
  const { api, errors } = await openRollout(page, ROUTE, { handlers: LAYOUT, ready: (p) => p.getByText('Admin access required') })
  await expect(page.locator('[data-settings-item="assistants"]')).toHaveCount(0)
  await networkQuiet(page, api)
  expect(requestsTo(api, /\/oauth\//)).toEqual([])
  assertHermetic(api, errors)
})
