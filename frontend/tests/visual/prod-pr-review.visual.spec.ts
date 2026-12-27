import { test, type Page } from '@playwright/test'
import { assertHermetic, openProductionPage, PINNED_TALL, THEMES, visualRegion } from '../lib/production-pages'
import { NOW, PROJECT_ID, USER } from './production/fixtures'
import { PR_REVIEW_HANDLERS, REVIEW_PATH } from './production/fixtures-pr-review'

test.use(PINNED_TALL)

for (const theme of THEMES) {
  test(`PR review with a cited change — ${theme}`, async ({ page }) => {
    const { api, errors } = await openProductionPage(page, REVIEW_PATH, {
      theme, now: NOW, me: USER, user: USER, projectId: PROJECT_ID, handlers: PR_REVIEW_HANDLERS,
      ready: (p: Page) => p.getByRole('region', { name: 'Change evidence' }),
    })
    await visualRegion(page, 'pr-review', theme, page.getByRole('region', { name: 'Pull request review' }))
    assertHermetic(api, errors)
  })
}
