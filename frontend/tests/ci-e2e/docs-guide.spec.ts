/**
 * The in-app guide (`/docs`, `/docs/:topic`), hermetic. The guide is the only place the product explains its own
 * rules, and the FAQ and troubleshooting topics are what a person reaches for when something is already wrong, so
 * the ways INTO a topic have to work:
 *
 *  - `/docs` opens the first topic; a deep link opens its own topic and marks it in the sidebar.
 *  - A link to a heading (`#fragment`), on the same topic or another one, lands ON that heading. The heading only
 *    exists after the Markdown renders, so the browser's own load-time scroll cannot do this.
 *  - A link to another topic changes topic inside the app: no reload.
 *  - An address that names no topic shows the first topic and offers no Previous / Next (a pager there would walk
 *    on from a page the address does not identify).
 *  - The filter searches the topics' text, not only their titles, and says so when nothing matches. Issue 999:
 *    what it finds is a ranked list of links (heading matches first), each with the words around the match.
 *  - Every topic in the sidebar opens with content of its own.
 *
 * The guide reads nothing from the server: any API call beyond the app shell's fails the test.
 */
import { expect, test, type Page } from '@playwright/test'
import { assertHermetic, openRollout } from '../lib/rollout'
import { LAYOUT } from '../visual/production/fixtures'

test.use({ viewport: { width: 1280, height: 900 }, timezoneId: 'UTC', locale: 'en-US', reducedMotion: 'reduce' })

const sidebar = (page: Page) => page.getByRole('navigation', { name: 'Documentation sections' })
const pager = (page: Page) => page.getByRole('navigation', { name: 'Documentation pages' })
const topic = (page: Page, label: string) => page.getByRole('article', { name: label, exact: true })
const current = (page: Page) => sidebar(page).locator('button[aria-current="page"]')
/** A topic's own title: the first heading of its Markdown (the page keeps the only level-1 heading). */
const title = (page: Page, label: string) => topic(page, label).getByRole('heading', { level: 2 }).first()
const filter = (page: Page) => sidebar(page).getByRole('searchbox', { name: 'Filter documentation' })
/** The search's results (issue 999): one link per matching topic, `data-doc-result` = the topic's id. */
const results = (page: Page) => sidebar(page).locator('a[data-doc-result]')
const result = (page: Page, id: string) => sidebar(page).locator(`a[data-doc-result="${id}"]`)

const open = (page: Page, path: string) =>
  openRollout(page, path, {
    handlers: [...LAYOUT],
    ready: (p) => p.getByRole('heading', { level: 1, name: 'Documentation', exact: true }),
  })

/** Marks this document; a full page load would lose the mark. */
async function markDocument(page: Page) {
  await page.evaluate(() => { (window as unknown as { __sameDocument?: boolean }).__sameDocument = true })
  return () => page.evaluate(() => (window as unknown as { __sameDocument?: boolean }).__sameDocument === true)
}

test.describe('the in-app guide', () => {
  test('/docs opens the first topic, and Next reads on from it without going back to the sidebar', async ({ page }) => {
    const { api, errors } = await open(page, '/docs')

    await expect(topic(page, 'What TestLookup is')).toBeVisible()
    await expect(current(page)).toHaveText('What TestLookup is')
    // The first topic has nothing before it.
    await expect(pager(page).getByRole('button')).toHaveCount(1)
    await expect(pager(page).getByRole('button')).toContainText('Next')

    // The task recipes come second (issue 997): the first topic's "Start here" table sends each role to them.
    await pager(page).getByRole('button', { name: /Step-by-step workflows/ }).click()

    await expect(page).toHaveURL(/\/docs\/workflows$/)
    await expect(topic(page, 'Step-by-step workflows')).toBeVisible()
    await expect(current(page)).toHaveText('Step-by-step workflows')
    // Next is pressed at the foot of a topic: the new one has to start at its top, not where the last one ended.
    await expect(title(page, 'Step-by-step workflows')).toBeInViewport()
    await expect(pager(page).getByRole('button', { name: /Previous.*What TestLookup is/ })).toBeVisible()
    assertHermetic(api, errors)
  })

  test('a deep link opens its own topic, and a link to a heading lands on that heading', async ({ page }) => {
    const { api, errors } = await open(page, '/docs/faq')

    const faq = topic(page, 'Frequently asked questions')
    await expect(title(page, 'Frequently asked questions')).toHaveText('Frequently asked questions')
    await expect(current(page)).toHaveText('Frequently asked questions')
    await expect(page.getByText('Short answers about each feature, and what to do when something goes wrong.')).toBeVisible()

    const target = faq.getByRole('heading', { level: 2, name: 'Problems: sending results' })
    await expect(target, 'the heading is far down the topic; if it starts on screen this proves nothing').not.toBeInViewport()
    const sameDocument = await markDocument(page)
    await faq.getByRole('link', { name: 'Problems: sending results' }).first().click()

    await expect(page).toHaveURL(/\/docs\/faq#problems-sending-results$/)
    await expect(target).toBeInViewport()
    expect(await sameDocument(), 'a heading link reloaded the app').toBe(true)
    assertHermetic(api, errors)
  })

  test('an address with a heading in it lands on the heading on first load', async ({ page }) => {
    const { api, errors } = await open(page, '/docs/faq#problems-sending-results')

    await expect(topic(page, 'Frequently asked questions').getByRole('heading', { level: 2, name: 'Problems: sending results' })).toBeInViewport()
    assertHermetic(api, errors)
  })

  test('a link to a heading on another topic changes topic inside the app and lands on that heading', async ({ page }) => {
    const { api, errors } = await open(page, '/docs/introduction')
    const sameDocument = await markDocument(page)

    await topic(page, 'What TestLookup is').getByRole('link', { name: 'Settings and administration' }).first().click()

    await expect(page).toHaveURL(/\/docs\/administration#who-can-open-what$/)
    await expect(current(page)).toHaveText('Settings and administration')
    await expect(topic(page, 'Settings and administration').getByRole('heading', { level: 2, name: 'Who can open what' })).toBeInViewport()
    expect(await sameDocument(), 'a link between topics reloaded the app').toBe(true)
    assertHermetic(api, errors)
  })

  test('an address that names no topic shows the first topic and offers no Previous or Next', async ({ page }) => {
    const { api, errors } = await open(page, '/docs/no-such-topic')

    await expect(title(page, 'What TestLookup is')).toBeVisible()
    await expect(pager(page)).toHaveCount(0)
    // The sidebar still works from here.
    await sidebar(page).getByRole('button', { name: 'Troubleshooting' }).click()
    await expect(page).toHaveURL(/\/docs\/troubleshooting$/)
    await expect(topic(page, 'Troubleshooting')).toBeVisible()
    assertHermetic(api, errors)
  })

  test('the last topic has a Previous and no Next', async ({ page }) => {
    const { api, errors } = await open(page, '/docs/legal')

    await expect(topic(page, 'Legal notice')).toBeVisible()
    await expect(pager(page).getByRole('button')).toHaveCount(1)
    await expect(pager(page).getByRole('button')).toContainText('Previous')
    await expect(pager(page).getByRole('button')).toContainText('Troubleshooting')
    assertHermetic(api, errors)
  })

  test('the filter searches what the topics say, keeps the open topic open, and says when nothing matches', async ({ page }) => {
    const { api, errors } = await open(page, '/docs/faq')
    const everything = await sidebar(page).getByRole('button').count()
    expect(everything, 'the sidebar lists the guide').toBeGreaterThan(20)

    // Issue 999: while something is typed the sidebar lists ranked results (links, one per topic, each with the
    // words around its match) in place of the topic buttons. A heading that says the word is above a plain mention.
    await filter(page).fill('quarantine')
    await expect(result(page, 'flaky')).toBeVisible()
    await expect(result(page, 'flaky')).toHaveAttribute('href', '/docs/flaky#quarantine-on-the-flaky-tests-page')
    await expect(result(page, 'flaky').locator('[data-doc-result-title]')).toContainText('Flaky tests')
    await expect(result(page, 'legal')).toHaveCount(0)
    await expect(sidebar(page).getByRole('button')).toHaveCount(0)
    const found = await results(page).count()
    expect(found).toBeGreaterThan(0)
    expect(found).toBeLessThan(everything)
    const kinds = await results(page).evaluateAll((links) => links.map((link) => link.getAttribute('data-doc-result-kind')))
    expect(kinds[0], 'a heading match is first').toBe('heading')
    expect(kinds.lastIndexOf('heading'), 'no text match above a heading match').toBeLessThan(kinds.indexOf('text'))

    // No title says "warranty": only the legal notice's own text and keywords do.
    await filter(page).fill('warranty')
    await expect(result(page, 'legal')).toBeVisible()
    await expect(result(page, 'flaky')).toHaveCount(0)

    // "ten minutes" is in no title, summary or keyword: only the text of Getting started (and the introduction that
    // points to it) says how long the first run takes. If that sentence is reworded, pick another phrase here.
    await filter(page).fill('ten minutes')
    await expect(result(page, 'getting-started'), 'the filter does not read the topics\' text').toBeVisible()
    await expect(result(page, 'getting-started').locator('[data-doc-result-snippet] mark'), 'the snippet marks the match').toHaveText('ten minutes')
    await expect(result(page, 'legal')).toHaveCount(0)

    await filter(page).fill('zzqx-not-a-word')
    await expect(results(page)).toHaveCount(0)
    await expect(sidebar(page).getByRole('button')).toHaveCount(0)
    await expect(sidebar(page)).toContainText('No topic matches “zzqx-not-a-word”.')
    // Filtering the list does not close what is being read.
    await expect(topic(page, 'Frequently asked questions')).toBeVisible()

    await filter(page).fill('')
    await expect(sidebar(page).getByRole('button')).toHaveCount(everything)
    assertHermetic(api, errors)
  })

  test('every topic in the sidebar opens with content of its own', async ({ page }) => {
    test.slow()
    const { api, errors } = await open(page, '/docs')
    const labels = (await sidebar(page).getByRole('button').allTextContents()).map((label) => label.trim())
    expect(labels.length, 'the sidebar lists the guide').toBeGreaterThan(20)
    expect(new Set(labels).size, 'two topics share a name').toBe(labels.length)

    const titles = new Set<string>()
    for (const label of labels) {
      await sidebar(page).getByRole('button', { name: label, exact: true }).click()
      await expect(current(page)).toHaveText(label)
      const article = topic(page, label)
      await expect(title(page, label)).toBeVisible()
      await expect(article, `${label} is listed but empty`).not.toContainText('This topic has no content yet.')
      expect((await article.innerText()).length, `${label} has almost nothing in it`).toBeGreaterThan(400)
      titles.add((await title(page, label).innerText()).trim())
    }
    // Each topic rendered its own document: a broken lookup shows the same page under every name.
    expect(titles.size).toBe(labels.length)
    assertHermetic(api, errors)
  })
})
