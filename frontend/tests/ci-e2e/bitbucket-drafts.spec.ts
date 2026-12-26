import { expect, test } from '@playwright/test'
import { assertHermetic, networkQuiet, openRollout } from '../lib/rollout'
import { PROJECT_ID } from '../visual/production/fixtures'
import { integrationsWorld, QA_LEAD } from '../visual/production/fixtures-integrations-runtime'
import { PREVIEW_API, PR_REVIEW_HANDLERS, REVIEW, REVIEW_PATH } from '../visual/production/fixtures-pr-review'

for (const cloud of [false, true]) {
  const edition = cloud ? 'bitbucket_cloud' : 'bitbucket_dc'
  const label = cloud ? 'Bitbucket Cloud' : 'Bitbucket Data Center'
  const base = cloud ? 'https://api.bitbucket.org' : 'https://stash.example.org'
  const path = `/api/v1/projects/${PROJECT_ID}`
  test(`Connect ${label} and enable drafting only for this project`, async ({ page }) => {
    const settings = `${path}/change-request-settings`
    const endpoint = `${path}/bitbucket/${edition}`
    const writes: unknown[] = []
    const hosts: (string | null)[] = []
    const policy = {
      git_provider: edition, enabled: false, target: 'bound', repository: 'acme/demo',
      excluded_paths: [], excluded_bots: [], agent_accounts: [], max_cases: 8, acceptance_limit: 50,
      auth_kind: 'pat', webhook_path: `/api/v1/webhooks/${edition}/projects/${PROJECT_ID}`,
      can_edit: true, blockers: [], webhook_configured: false, comment_enabled: false,
    }
    const { api, errors } = await openRollout(page, '/settings/integrations#' + edition, {
      user: QA_LEAD,
      handlers: [
        [endpoint, req => {
          writes.push(req.route.request().postDataJSON())
          return { id: 'new', repository: 'acme/demo', api_base: base, comment_author: null }
        }, 'PUT'],
        [endpoint, () => null],
        [settings, req => {
          writes.push(req.route.request().postDataJSON())
          return { ...policy, enabled: true }
        }, 'PUT'],
        [settings, req => {
          hosts.push(req.url.searchParams.get('git_provider'))
          return policy
        }],
        ...integrationsWorld().handlers,
      ],
      ready: p => p.getByLabel('Bitbucket edition'),
    })
    await expect(page.getByLabel('Bitbucket edition')).toHaveValue(edition)
    if (!cloud) await page.getByLabel('HTTPS base URL', { exact: true }).fill(base)
    await page.getByLabel(cloud ? 'Workspace and repository' : 'Project key and repository').fill('acme/demo')
    const token = page.getByLabel(cloud ? 'Repository access token' : 'Personal access token', { exact: true })
    await token.fill('synthetic-example')
    await page.getByRole('button', { name: 'Save Bitbucket connection' }).click()
    await page.getByLabel('Enable drafts for acme/demo').check()
    await expect(token).toHaveValue('')
    await expect(page.getByText(label + ' webhook')).toBeVisible()
    await page.getByRole('button', { name: 'Save draft settings' }).click()
    await expect(page.getByText('Pull request settings saved.')).toBeVisible()
    await networkQuiet(page, api)
    expect([...new Set(hosts)]).toEqual([edition])
    expect(writes).toEqual([
      { expected_id: null, api_base: base, repository: 'acme/demo', token: 'synthetic-example', comment_author: null },
      { git_provider: edition, target: 'bound', enabled: true, max_cases: 8, acceptance_limit: 50,
        excluded_paths: [], excluded_bots: [], agent_accounts: [], comment_enabled: false },
    ])
    assertHermetic(api, errors)
  })

  test(`Review a saved PR with ${label} commit links`, async ({ page }) => {
    const root = cloud ? 'https://bitbucket.org/acme/demo' : base + '/projects/ACME/repos/demo'
    const url = root + '/pull-requests/7' + (cloud ? '' : '/overview')
    const blob = root + (cloud ? `/src/${REVIEW.head_sha}/a.ts#lines-36` : `/browse/a.ts?at=${REVIEW.head_sha}#36`)
    const { api, errors } = await openRollout(page, REVIEW_PATH, {
      handlers: [
        [PREVIEW_API, () => ({
          ...REVIEW, url, provider: edition,
          cases: [{ ...REVIEW.cases[0], evidence: [{ ...REVIEW.cases[0].evidence[0], url: blob }] }],
        })],
        ...PR_REVIEW_HANDLERS,
      ],
      ready: p => p.getByRole('region', { name: 'Pull request review' }),
    })
    await expect(page.getByRole('link', { name: 'Open PR' })).toHaveAttribute('href', url)
    await expect(page.getByRole('link', { name: new RegExp('View .+ on ' + label) })).toHaveAttribute('href', blob)
    await networkQuiet(page, api)
    assertHermetic(api, errors)
  })
}
