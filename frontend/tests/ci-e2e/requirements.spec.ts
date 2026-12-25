import { expect, test } from '@playwright/test'
import { openRollout } from '../lib/rollout'
import { testLibraryWorld } from '../visual/production/fixtures-in-page-b'
import { CASES_API, TESTER } from '../visual/production/fixtures-test-library'

test('tester reviews a contradiction and saves linked draft cases', async ({ page }, info) => {
  const items = [
    { id: 'R1', ears: 'Apply one discount per order', source: 'Only one code per order', source_found: true, blocking_ambiguity: 'Can customers combine codes?' },
    { id: 'R2', ears: 'Reject expired codes', source: 'Reject expired codes', source_found: true },
  ]
  const draft = {
    title: 'Apply a second discount code', requirement_refs: ['R1'], test_type: 'functional',
    priority: 'high', severity: 'major', steps: [], expected_result: 'Must check: The first discount remains unchanged.',
  }
  const { errors } = await openRollout(page, '/test-management', {
    user: TESTER,
    ready: p => p.getByRole('heading', { name: 'Test Case Management', level: 1 }),
    handlers: [
      [CASES_API + '/ai-requirements/async', () => ({ task_id: 'extract', status: 'queued' }), 'POST'],
      [CASES_API + '/ai-task/extract', () => ({ status: 'success', result: { requirements: items, open_questions: [] } })],
      [CASES_API + '/ai-generate/async', () => ({ task_id: 'generate', status: 'queued' }), 'POST'],
      [CASES_API + '/ai-task/generate', () => ({ status: 'success', result: {
        generation_mode: 'raw', batch_id: 'b', created_ids: ['a'], citations: [], gaps_noted: [], test_cases: [draft],
        confirmed: { items: [{ ...items[0], answer: 'No' }, items[1]], questions: [], continue_unanswered: false },
      } })],
      ...testLibraryWorld().handlers,
    ],
  })
  await page.getByRole('button', { name: 'AI Generate', exact: true }).first().click()
  const form = page.getByRole('region', { name: 'AI Generate Test Cases' })
  await form.getByLabel('What to generate test cases for').fill('Only one code per order. Customers can combine codes. Reject expired codes.')
  await form.getByText('Find requirements', { exact: true }).click()
  const generate = form.getByRole('button', { name: 'Generate test cases', exact: true })
  await expect(generate).toBeDisabled()
  await form.screenshot({ path: info.outputPath('review.png') })
  await form.getByLabel('Answer for R1').fill('No')
  await generate.click()
  await expect(form.getByText('No draft case')).toBeVisible()
  await expect(form.getByText('Accept draft')).toHaveCount(0)
  await expect(form.getByText(/Must check/)).toBeVisible()
  await form.screenshot({ path: info.outputPath('drafts.png') })
  expect(errors).toEqual([])
})
