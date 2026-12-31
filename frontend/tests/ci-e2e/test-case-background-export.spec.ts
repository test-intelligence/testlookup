/**
 * Test cases › Export, when the selection is too large to download directly (TM-2 E4), hermetic.
 *
 * A direct export holds 10,000 cases. Above that the server answers `422 export_too_large` and writes nothing, and
 * the page exports the SAME selection as a background job: start it, read it until it settles, then download the
 * file through a single-use ticket link.
 *
 *  - The job is started for this project, in the format that was chosen, with the list's filters.
 *  - An export started here downloads by itself when it finishes, and says how many cases it holds.
 *  - A ticket link that is not this job's same-origin download route is never navigated to.
 *  - An export already in progress (409 `export_running`) is adopted, not reported as a failure to retry.
 *  - An export found on return waits for its Download button: opening a menu must not start a download.
 *  - A job that failed says the server's reason. A refusal that is not about size starts nothing.
 *  - A QA lead's version-history export goes to the history job, in the history's own format.
 *
 * Harness: `tests/lib/rollout.ts` (fail closed). Fixtures: `caseFiltersWorld()` (`fixtures-test-library.ts`).
 */
import { expect, test, type Page } from '@playwright/test'
import { respond, type ApiHandlers } from '../lib/production-pages'
import { assertHermetic, openRollout, requestsTo } from '../lib/rollout'
import { recording, type Write } from '../lib/public-pages'
import { PROJECT_ID } from '../visual/production/fixtures'
import {
  caseFiltersWorld,
  EXPORT_API,
  EXPORT_JOBS_API,
  EXPORT_V2_API,
  LIBRARY_USERS,
  type LibraryRole,
} from '../visual/production/fixtures-test-library'

test.use({ viewport: { width: 1440, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const JOB_ID = '00000000-0000-4000-8000-00000000e401'
const JOB_API = `${EXPORT_JOBS_API}/${JOB_ID}`
const START_CASES_API = `${EXPORT_JOBS_API}/cases`
const START_HISTORY_API = `${EXPORT_JOBS_API}/history`
const TICKET_API = `${JOB_API}/download-ticket`
const FILE_API = `/api/v1/test-management-downloads/${JOB_ID}`
const HISTORY_EXPORT_API = '/api/v1/test-management/cases/history/export'
const TICKET = `${FILE_API}?ticket=one-use-ticket`

const TOO_LARGE = respond(422, {
  detail: { code: 'export_too_large', message: 'This selection holds 12,345 cases; a direct export holds 10,000.', limit: 10000 },
})
const STARTED = 'This export is too large to download directly, so it is being prepared in the background. The download starts when it is ready.'
const PREPARING = 'Preparing the file. You can keep working; the download starts when it is ready.'

const job = (over: Record<string, unknown> = {}) => ({
  id: JOB_ID, project_id: PROJECT_ID, kind: 'cases', format: 'csv', status: 'queued', row_count: null, bytes: null,
  file_name: null, error_code: null, error: null, requested_at: '2026-09-18T11:59:00Z', finished_at: null, expires_at: null,
  ...over,
})
const READY = { status: 'succeeded', row_count: 12345, bytes: 2_000_000, file_name: 'test-cases.csv', finished_at: '2026-09-18T12:00:00Z', expires_at: '2026-09-19T12:00:00Z' }

/** The file itself: an attachment, so the browser saves it and the page stays where it is. */
const FILE: ApiHandlers[number] = [FILE_API, () => respond(200, { saved: true }, { 'content-disposition': 'attachment; filename="test-cases.csv"' })]

const tmReady = (p: Page) => p.getByRole('heading', { name: 'Test Case Management', level: 1 })
const rows = (p: Page) => p.locator('[data-primary] tbody tr[data-case-row]:not([data-in-page-row])')
const exportButton = (p: Page) => p.getByRole('button', { name: 'Export', exact: true })

async function open(page: Page, handlers: ApiHandlers, role: LibraryRole = 'QA_ENGINEER', path = '/test-management') {
  const world = caseFiltersWorld({ role })
  // Listed first: the first matching fixture answers.
  const opened = await openRollout(page, path, { handlers: [...handlers, ...world.handlers], ready: tmReady, user: LIBRARY_USERS[role] })
  await expect(rows(page).first()).toBeVisible()
  return opened
}

async function choose(page: Page, format: RegExp) {
  await exportButton(page).click()
  await page.getByRole('menuitem', { name: format }).click()
}

const downloads = (page: Page) => {
  const seen: string[] = []
  page.on('download', (download) => seen.push(download.url()))
  return seen
}

test.describe('Test cases: an export too large to download directly', () => {
  test('is prepared in the background for the same selection, and downloads by itself when it is ready', async ({ page }) => {
    const writes: Write[] = []
    let reads = 0
    const { api, errors } = await open(page, [
      [EXPORT_V2_API, () => TOO_LARGE],
      [START_CASES_API, recording(writes, () => job()), 'POST'],
      [JOB_API, () => (++reads === 1 ? job({ status: 'running' }) : job(READY))],
      [TICKET_API, recording(writes, () => ({ url: TICKET })), 'POST'],
      FILE,
    ], 'QA_ENGINEER', '/test-management?status=draft,review_requested&owner=me')
    const saved = downloads(page)

    await choose(page, /^CSV, all fields/)

    await expect(page.getByText(STARTED, { exact: true })).toBeVisible()
    // The same selection as the refused direct export: this project, this format, the list's filters.
    expect(writes).toEqual([{ line: `POST ${START_CASES_API}`, body: { format: 'csv', status: ['draft', 'review_requested'], owner: 'me' } }])
    expect(new URL(requestsTo(api, START_CASES_API)[0].slice(5), 'http://x').searchParams.get('project_id')).toBe(PROJECT_ID)
    const direct = new URL(requestsTo(api, EXPORT_V2_API)[0].slice(4), 'http://x').searchParams
    expect(direct.getAll('status')).toEqual(['draft', 'review_requested'])
    expect(direct.get('owner')).toBe('me')

    // While it is prepared the button says so, and the menu says what is happening.
    await expect(exportButton(page)).toHaveAttribute('title', 'An export is being prepared in the background')
    await exportButton(page).click()
    await expect(page.getByText(PREPARING, { exact: true })).toBeVisible()
    await page.keyboard.press('Escape')

    await expect(page.getByText('The export is ready: 12,345 cases. The download has started.', { exact: true })).toBeVisible({ timeout: 15_000 })
    await expect.poll(() => saved).toEqual([expect.stringContaining(TICKET)])
    expect(writes.filter((write) => write.line === `POST ${TICKET_API}`), 'one ticket for one download').toHaveLength(1)
    expect(new URL(page.url()).pathname, 'saving the file took the page away').toBe('/test-management')
    await expect(exportButton(page)).toHaveAttribute('title', 'Export test cases')
    assertHermetic(api, errors)
  })

  test('"Excel" is too large as well: the job writes the all-fields workbook, and the notice says which file it is', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await open(page, [
      [EXPORT_API, () => TOO_LARGE],
      [START_CASES_API, recording(writes, () => job({ format: 'xlsx-v2' })), 'POST'],
      [JOB_API, () => job({ format: 'xlsx-v2', status: 'running' })],
    ])

    await choose(page, /^Excel(?!,)/)

    await expect(page.getByText(`${STARTED} The file is the "Excel, all fields" workbook.`, { exact: true })).toBeVisible()
    expect(writes).toEqual([{ line: `POST ${START_CASES_API}`, body: { format: 'xlsx-v2' } }])
    assertHermetic(api, errors)
  })

  for (const [name, url] of [
    ['another origin', `https://files.example${FILE_API}?ticket=one-use-ticket`],
    ['another export', '/api/v1/test-management-downloads/00000000-0000-4000-8000-00000000ffff?ticket=one-use-ticket'],
    ['another route', '/api/v1/auth/logout?ticket=one-use-ticket'],
  ] as const) {
    test(`a ticket link to ${name} is never followed`, async ({ page }) => {
      const { api, errors } = await open(page, [
        [EXPORT_V2_API, () => TOO_LARGE],
        [START_CASES_API, () => job(), 'POST'],
        [JOB_API, () => job(READY)],
        [TICKET_API, () => ({ url }), 'POST'],
      ])
      const saved = downloads(page)
      const left: string[] = []
      page.on('request', (request) => { if (request.isNavigationRequest()) left.push(request.url()) })

      await choose(page, /^CSV, all fields/)

      await expect(page.getByText('A download link cannot be issued right now. Try again in a moment.', { exact: true })).toBeVisible({ timeout: 15_000 })
      await expect(page.getByText(/The export is ready/)).toHaveCount(0)
      expect(saved).toEqual([])
      expect(left, 'the page navigated to a link the server sent').toEqual([])
      expect(api.offHost).toEqual([])
      assertHermetic(api, errors)
    })
  }

  test('an export already in progress is the one that is waited for, with the server\'s sentence', async ({ page }) => {
    const { api, errors } = await open(page, [
      [EXPORT_V2_API, () => TOO_LARGE],
      [START_CASES_API, () => respond(409, {
        detail: { code: 'export_running', message: 'An export of this project is already being prepared. Wait for it to finish.', job_id: JOB_ID },
      }), 'POST'],
      [JOB_API, () => job({ status: 'running' })],
    ])

    await choose(page, /^JSON/)

    await expect(page.getByText('An export of this project is already being prepared. Wait for it to finish.', { exact: true })).toBeVisible()
    await expect(exportButton(page)).toHaveAttribute('title', 'An export is being prepared in the background')
    await exportButton(page).click()
    await expect(page.getByText(PREPARING, { exact: true })).toBeVisible()
    assertHermetic(api, errors)
  })

  test('an export found on return waits for its Download button', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await open(page, [
      [EXPORT_JOBS_API, () => ({ items: [job({ ...READY, id: 'older', status: 'expired', file_name: null }), job(READY)] })],
      [TICKET_API, recording(writes, () => ({ url: TICKET })), 'POST'],
      FILE,
    ])
    const saved = downloads(page)
    expect(requestsTo(api, EXPORT_JOBS_API), 'a page that never opens Export asks for nothing').toHaveLength(0)

    await exportButton(page).click()

    const download = page.getByRole('button', { name: 'Download', exact: true })
    await expect(download).toBeVisible()
    await expect(page.getByText('12,345 cases · ready until Sep 19, 12:00', { exact: true })).toBeVisible()
    expect(writes, 'opening the menu asked for a ticket').toEqual([])
    expect(saved).toEqual([])

    await download.click()

    await expect.poll(() => saved).toEqual([expect.stringContaining(TICKET)])
    expect(writes).toHaveLength(1)
    assertHermetic(api, errors)
  })

  test('a download refused because the file expired says so and shows the export as it is now', async ({ page }) => {
    let expired = false
    const { api, errors } = await open(page, [
      [EXPORT_JOBS_API, () => ({ items: [job(READY)] })],
      [TICKET_API, () => {
        expired = true
        return respond(410, { detail: { code: 'export_expired', message: 'This export has expired. Start it again.' } })
      }, 'POST'],
      [JOB_API, () => job(expired ? { ...READY, status: 'expired', file_name: null } : READY)],
    ])
    const saved = downloads(page)

    await exportButton(page).click()
    await page.getByRole('button', { name: 'Download', exact: true }).click()

    await expect(page.getByText('This export has expired. Start it again.', { exact: true })).toBeVisible()
    // The Download button goes with the file: an expired export has nothing to offer.
    await expect(page.getByRole('button', { name: 'Download', exact: true })).toHaveCount(0)
    await expect(page.getByText(/ready until/)).toHaveCount(0)
    expect(saved).toEqual([])
    assertHermetic(api, errors)
  })

  test('a job that failed says the server\'s reason, and nothing is downloaded', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await open(page, [
      [EXPORT_V2_API, () => TOO_LARGE],
      [START_CASES_API, () => job(), 'POST'],
      [JOB_API, () => job({ status: 'failed', error_code: 'storage_unavailable', error: 'The file store did not accept the export.' })],
      [TICKET_API, recording(writes, () => ({ url: TICKET })), 'POST'],
    ])

    await choose(page, /^CSV, all fields/)

    await expect(page.getByText('The file store did not accept the export.', { exact: true }).first()).toBeVisible({ timeout: 15_000 })
    await expect(exportButton(page)).toHaveAttribute('title', 'Export test cases')
    expect(writes, 'a failed export asked for a download ticket').toEqual([])
    assertHermetic(api, errors)
  })

  test('a refusal that is not about size is said as it is, and no background export is started', async ({ page }) => {
    const { api, errors } = await open(page, [
      [EXPORT_V2_API, () => respond(403, { detail: 'You are not a member of this project.' })],
    ])

    await choose(page, /^CSV, all fields/)

    await expect(page.getByText('You are not a member of this project.', { exact: true })).toBeVisible()
    expect(requestsTo(api, START_CASES_API)).toHaveLength(0)
    await expect(exportButton(page)).toHaveAttribute('title', 'Export test cases')
    assertHermetic(api, errors)
  })

  test('a QA lead\'s version history that is too large goes to the history job, in the history\'s format', async ({ page }) => {
    const writes: Write[] = []
    const { api, errors } = await open(page, [
      [HISTORY_EXPORT_API, () => TOO_LARGE],
      [START_HISTORY_API, recording(writes, () => job({ kind: 'history', format: 'xlsx' })), 'POST'],
      [START_CASES_API, recording(writes, () => job()), 'POST'],
      [JOB_API, () => job({ kind: 'history', format: 'xlsx', status: 'running' })],
    ], 'QA_LEAD', '/test-management?status=draft')

    await choose(page, /^History, Excel/)

    await expect(page.getByText(STARTED, { exact: true })).toBeVisible()
    expect(writes).toEqual([{ line: `POST ${START_HISTORY_API}`, body: { format: 'xlsx', status: ['draft'] } }])
    assertHermetic(api, errors)
  })

  test('the version history is not offered below QA lead', async ({ page }) => {
    const { api, errors } = await open(page, [])

    await exportButton(page).click()

    await expect(page.getByRole('menuitem', { name: /^CSV, all fields/ })).toBeVisible()
    await expect(page.getByRole('menuitem', { name: /^History/ })).toHaveCount(0)
    assertHermetic(api, errors)
  })
})
