/**
 * Settings › Seed data (`/settings/seed-data`, development builds only), hermetic.
 *
 * The page reads one status (`GET /api/v1/dev/seed/status`) and has three actions: Load (`POST /dev/seed`), Reset
 * (`POST /dev/seed/reset`) and Delete (`DELETE /dev/seed`). The route admits a QA lead; the three writes are
 * administrator-only on the server (`backend/app/routers/seed.py`), so a QA lead meets a refusal.
 *
 *  - The status line says which of the three states the server reported, and Delete is off when nothing is loaded.
 *  - Each button sends its own request, once, then shows the server's message and output and re-reads the status.
 *  - While an action runs the page says which one, and none of the three buttons can start another.
 *  - A refusal shows the server's reason once, leaves the status as it was and gives the buttons back.
 *  - The output of an earlier action is taken down when the next action starts.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed). The lane runs the Vite dev server, where the page exists.
 */
import { expect, test, type Page } from '@playwright/test'
import { respond, type ApiHandlers } from '../lib/production-pages'
import { assertHermetic, openRollout, requestsTo } from '../lib/rollout'
import { LAYOUT } from '../visual/production/fixtures'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const SEED_API = '/api/v1/dev/seed'
const STATUS_API = `${SEED_API}/status`
const RESET_API = `${SEED_API}/reset`

const LOADED = 'Seed data is loaded'
const ABSENT = 'No seed data present'
const UNKNOWN = 'Unable to check seed status — API may be unavailable'

const load = (p: Page) => p.getByRole('button', { name: 'Load Seed Data', exact: true })
const reset = (p: Page) => p.getByRole('button', { name: 'Reset Seed Data', exact: true })
const remove = (p: Page) => p.getByRole('button', { name: 'Delete Seed Data', exact: true })
const output = (p: Page) => p.locator('section', { has: p.getByRole('heading', { name: 'Output', exact: true }) }).locator('pre')

/** A server whose seed state the three writes change, as the real routes do. */
function seedServer(seeded: boolean) {
  const state = { seeded }
  const handlers: ApiHandlers = [
    [STATUS_API, () => ({ seeded: state.seeded })],
    [SEED_API, () => { state.seeded = true; return { status: 'ok', message: 'Seed data loaded', output: 'created 3 projects\ncreated 42 runs' } }, 'POST'],
    [RESET_API, () => { state.seeded = true; return { status: 'ok', message: 'Seed data reset', output: 'wiped\nrecreated 42 runs' } }, 'POST'],
    [SEED_API, () => { state.seeded = false; return { status: 'ok', message: 'Seed data deleted', output: 'removed 42 runs' } }, 'DELETE'],
  ]
  return { state, handlers }
}

function open(page: Page, handlers: ApiHandlers) {
  // Listed first: the first matching fixture answers.
  return openRollout(page, '/settings/seed-data', {
    handlers: [...handlers, ...LAYOUT],
    ready: (p) => p.getByRole('heading', { name: 'Seed Data', level: 1 }),
  })
}

/** The requests that change seed data, in the order they were sent. */
const writes = (api: Parameters<typeof requestsTo>[0]) =>
  [...requestsTo(api, SEED_API), ...requestsTo(api, RESET_API)].filter((line) => !line.startsWith('GET '))

test.describe('Seed data: the status', () => {
  test('loaded data is reported, and all three actions are offered', async ({ page }) => {
    const { api, errors } = await open(page, seedServer(true).handlers)

    await expect(page.getByText(LOADED, { exact: true })).toBeVisible()
    await expect(page.getByText(ABSENT, { exact: true })).toHaveCount(0)
    await expect(load(page)).toBeEnabled()
    await expect(reset(page)).toBeEnabled()
    await expect(remove(page)).toBeEnabled()
    await expect(page.getByText('Development environment only', { exact: true })).toBeVisible()
    expect(writes(api), 'opening the page changed seed data').toEqual([])
    assertHermetic(api, errors)
  })

  test('with nothing loaded there is nothing to delete', async ({ page }) => {
    const { api, errors } = await open(page, seedServer(false).handlers)

    await expect(page.getByText(ABSENT, { exact: true })).toBeVisible()
    await expect(page.getByText(LOADED, { exact: true })).toHaveCount(0)
    await expect(remove(page)).toBeDisabled()
    await expect(load(page)).toBeEnabled()
    await expect(reset(page)).toBeEnabled()
    assertHermetic(api, errors)
  })

  test('a status the server could not give is said, not shown as "nothing loaded"', async ({ page }) => {
    const { api, errors } = await open(page, [[STATUS_API, () => respond(503, { detail: 'Database unavailable' })]])

    await expect(page.getByText(UNKNOWN, { exact: true })).toBeVisible()
    await expect(page.getByText(ABSENT, { exact: true })).toHaveCount(0)
    await expect(page.getByText(LOADED, { exact: true })).toHaveCount(0)
    // The check is not repeated behind the reader's back: a retry would come within 15 s.
    await page.clock.fastForward(30_000)
    await expect(page.getByText(UNKNOWN, { exact: true })).toBeVisible()
    expect(requestsTo(api, STATUS_API)).toHaveLength(1)
    assertHermetic(api, errors)
  })
})

test.describe('Seed data: the three actions', () => {
  test('Load sends one load request, then shows the message, the output and the new status', async ({ page }) => {
    const { api, errors } = await open(page, seedServer(false).handlers)
    await expect(page.getByText(ABSENT, { exact: true })).toBeVisible()
    await expect(output(page)).toHaveCount(0)

    await load(page).click()

    await expect(page.getByText('Seed data loaded', { exact: true })).toBeVisible()
    await expect(output(page)).toHaveText('created 3 projects\ncreated 42 runs')
    await expect(page.getByText(LOADED, { exact: true })).toBeVisible()
    await expect(remove(page)).toBeEnabled()
    expect(writes(api)).toEqual([`POST ${SEED_API}`])
    expect(requestsTo(api, STATUS_API), 'the status was not read again after the load').toHaveLength(2)
    assertHermetic(api, errors)
  })

  test('Reset sends one reset request and nothing else', async ({ page }) => {
    const { api, errors } = await open(page, seedServer(true).handlers)
    await expect(page.getByText(LOADED, { exact: true })).toBeVisible()

    await reset(page).click()

    await expect(page.getByText('Seed data reset', { exact: true })).toBeVisible()
    await expect(output(page)).toHaveText('wiped\nrecreated 42 runs')
    await expect(page.getByText(LOADED, { exact: true })).toBeVisible()
    expect(writes(api)).toEqual([`POST ${RESET_API}`])
    assertHermetic(api, errors)
  })

  test('Delete sends one delete request, and then there is nothing left to delete', async ({ page }) => {
    const { api, errors } = await open(page, seedServer(true).handlers)
    await expect(remove(page)).toBeEnabled()

    await remove(page).click()

    await expect(page.getByText('Seed data deleted', { exact: true })).toBeVisible()
    await expect(output(page)).toHaveText('removed 42 runs')
    await expect(page.getByText(ABSENT, { exact: true })).toBeVisible()
    await expect(remove(page)).toBeDisabled()
    expect(writes(api)).toEqual([`DELETE ${SEED_API}`])
    assertHermetic(api, errors)
  })

  test('an action with no output shows no empty Output panel', async ({ page }) => {
    const { api, errors } = await open(page, [
      [STATUS_API, () => ({ seeded: true })],
      [SEED_API, () => ({ status: 'ok', message: 'Seed data loaded', output: '' }), 'POST'],
    ])

    await load(page).click()

    await expect(page.getByText('Seed data loaded', { exact: true })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Output', exact: true })).toHaveCount(0)
    assertHermetic(api, errors)
  })

  test('the output of one action is taken down when the next one starts', async ({ page }) => {
    const server = seedServer(false)
    let letResetFinish = () => {}
    const held = new Promise<void>((resolve) => { letResetFinish = resolve })
    const { api, errors } = await open(page, [
      [RESET_API, async () => { await held; return { status: 'ok', message: 'Seed data reset', output: 'wiped\nrecreated 42 runs' } }, 'POST'],
      ...server.handlers,
    ])
    await load(page).click()
    await expect(output(page)).toHaveText('created 3 projects\ncreated 42 runs')

    await reset(page).click()
    await expect(page.getByText('Resetting seed data...')).toBeVisible()
    // The load's output would read as the reset's while it runs.
    await expect(output(page)).toHaveCount(0)

    letResetFinish()
    await expect(output(page)).toHaveText('wiped\nrecreated 42 runs')
    assertHermetic(api, errors)
  })
})

test.describe('Seed data: while an action runs', () => {
  test('the page says which action is running, and no button can start a second one', async ({ page }) => {
    const server = seedServer(true)
    let letLoadFinish = () => {}
    const held = new Promise<void>((resolve) => { letLoadFinish = resolve })
    const { api, errors } = await open(page, [
      [SEED_API, async () => { await held; return { status: 'ok', message: 'Seed data loaded', output: 'done' } }, 'POST'],
      ...server.handlers,
    ])
    await expect(remove(page)).toBeEnabled()

    await load(page).click()

    await expect(page.getByText('Loading seed data...')).toBeVisible()
    await expect(page.getByText('This may take a minute.')).toBeVisible()
    await expect(load(page)).toBeDisabled()
    await expect(reset(page)).toBeDisabled()
    await expect(remove(page)).toBeDisabled()
    // A click the browser would refuse anyway; `force` proves the handler is off too, not only the pointer.
    await load(page).click({ force: true })
    await reset(page).click({ force: true })
    await remove(page).click({ force: true })
    expect(writes(api)).toEqual([`POST ${SEED_API}`])

    letLoadFinish()
    await expect(page.getByText('Seed data loaded', { exact: true })).toBeVisible()
    await expect(page.getByText('Loading seed data...')).toHaveCount(0)
    await expect(load(page)).toBeEnabled()
    await expect(reset(page)).toBeEnabled()
    await expect(remove(page)).toBeEnabled()
    expect(writes(api)).toEqual([`POST ${SEED_API}`])
    assertHermetic(api, errors)
  })
})

test.describe('Seed data: a refusal', () => {
  const FORBIDDEN = 'Requires the ADMIN role'

  for (const action of [
    { name: 'Load', button: load, line: `POST ${SEED_API}`, handler: [SEED_API, () => respond(403, { detail: FORBIDDEN }), 'POST'] as const },
    { name: 'Reset', button: reset, line: `POST ${RESET_API}`, handler: [RESET_API, () => respond(403, { detail: FORBIDDEN }), 'POST'] as const },
    { name: 'Delete', button: remove, line: `DELETE ${SEED_API}`, handler: [SEED_API, () => respond(403, { detail: FORBIDDEN }), 'DELETE'] as const },
  ]) {
    test(`${action.name} refused for a QA lead: the server's reason once, the status unchanged`, async ({ page }) => {
      const { api, errors } = await open(page, [action.handler, [STATUS_API, () => ({ seeded: true })]])
      await expect(page.getByText(LOADED, { exact: true })).toBeVisible()

      await action.button(page).click()

      // Once: the page reports its own refusals, so the shared error toast stays out of it.
      await expect(page.getByText(FORBIDDEN)).toHaveCount(1)
      await expect(page.getByText(FORBIDDEN)).toBeVisible()
      await expect(page.getByRole('heading', { name: 'Output', exact: true })).toHaveCount(0)
      await expect(page.getByText(LOADED, { exact: true })).toBeVisible()
      await expect(load(page)).toBeEnabled()
      await expect(reset(page)).toBeEnabled()
      await expect(remove(page)).toBeEnabled()
      expect(writes(api)).toEqual([action.line])
      assertHermetic(api, errors)
    })
  }

  test('a failed script shows the server\'s account of it, and the action can be tried again', async ({ page }) => {
    let attempt = 0
    const { api, errors } = await open(page, [
      [STATUS_API, () => ({ seeded: attempt > 1 })],
      [SEED_API, () => {
        attempt += 1
        return attempt === 1
          ? respond(500, { detail: 'Seed script failed: connection refused' })
          : { status: 'ok', message: 'Seed data loaded', output: 'created 42 runs' }
      }, 'POST'],
    ])
    await expect(page.getByText(ABSENT, { exact: true })).toBeVisible()

    await load(page).click()
    await expect(page.getByText(/Seed script failed: connection refused/)).toHaveCount(1)
    await expect(page.getByText(ABSENT, { exact: true })).toBeVisible()

    await load(page).click()
    await expect(page.getByText('Seed data loaded', { exact: true })).toBeVisible()
    await expect(page.getByText(LOADED, { exact: true })).toBeVisible()
    expect(writes(api)).toEqual([`POST ${SEED_API}`, `POST ${SEED_API}`])
    assertHermetic(api, errors)
  })
})
