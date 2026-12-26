/**
 * TM-5 X8: the report of a run. Every number is the server's, a list that is
 * cut says so, and each link leads to what it names.
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/services/testManagementService', async (importOriginal) => ({
  testManagementService: {
    ...(await importOriginal<typeof import('@/services/testManagementService')>()).testManagementService, getPlanRunReport: vi.fn(),
  },
}))
vi.mock('@/components/charts/BurndownChart', () => ({
  default: ({ title, takeaway, model }: { title: string; takeaway: string; model: { rows: Array<{ remaining: number }> } }) => (
    <div data-burndown={model.rows.map((row) => row.remaining).join(',')}>{title}: {takeaway}</div>
  ),
}))

import { testManagementService } from '@/services/testManagementService'
import { PLAN_ID, RUN_ID, counts, planRun, refused, reportPerson, runItem, runReport } from '@/test/planRunMocks'
import RunReport from './RunReport'
import { NO_PROBLEMS } from './planRunsModel'

const service = vi.mocked(testManagementService)
const opened = { onOpenCase: vi.fn(), onOpenRun: vi.fn(), onOpenPerson: vi.fn() }

async function show(over: Parameters<typeof runReport>[0] = {}) {
  service.getPlanRunReport.mockResolvedValue(runReport(over))
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><RunReport runId={RUN_ID} {...opened} /></SWRConfig>,
  )
  await screen.findByRole('button', { name: /Export/ })
}
const section = (name: string) => document.querySelector(`[data-run-report-section="${name}"]`) as HTMLElement
const cells = (row: Element) => [...row.querySelectorAll('td')].map((cell) => cell.textContent)

beforeEach(() => vi.clearAllMocks())

describe('RunReport', () => {
  it('draws the burndown and says where it stands', async () => {
    await show()
    expect(document.querySelector('[data-burndown="4,3,2"]')).toHaveTextContent('Burndown: 2 of 4 test cases have no result yet.')
  })

  it('has a row for every suite, the test cases without one included', async () => {
    await show()
    const [checkout, none] = [...section('suites').querySelectorAll('tbody tr')]
    expect(cells(checkout)).toEqual(['Checkout', '', '1', '1', '0', '0', '1', '3'])
    expect(cells(none)).toEqual(['No suite', '', '0', '0', '0', '0', '1', '1'])
    expect(section('suites')).not.toHaveTextContent('The first')
  })

  it('says how many a cut list leaves out', async () => {
    await show({ suites_total: 340, problems_total: 1200 })
    expect(section('suites')).toHaveTextContent('The first 2 of 340 suites. Export the run for all of them.')
    expect(section('problems')).toHaveTextContent('The first 1 of 1,200 test cases. Export the run for all of them.')
  })

  it('names a person who is assigned to something as a link to their test cases', async () => {
    await show({ people: [
      reportPerson(), reportPerson({ user_id: 'u-2', name: 'Quinn Engineer', assigned: 0, to_do: 0 }),
      reportPerson({ user_id: null, name: null, assigned: 0, to_do: 0 }),
    ] })
    const people = within(section('people'))
    expect(cells(section('people').querySelector('tbody tr') as Element)).toEqual(['Tess Tester', '3', '1', '2', '1', '1', '0', '0'])
    expect(people.getByText('Deleted account')).toBeInTheDocument()
    expect(people.getAllByRole('button').map((button) => button.textContent)).toEqual(['Tess Tester'])
    expect(section('people')).toHaveTextContent('1 test case without a result is assigned to nobody.')
    fireEvent.click(people.getByRole('button', { name: 'Tess Tester' }))
    expect(opened.onOpenPerson.mock.calls).toEqual([[{ id: 'u-1', name: 'Tess Tester' }]])
  })

  it('says so when nobody recorded or was assigned anything', async () => {
    await show({ people: [], unassigned_to_do: 4, problems: [], problems_total: 0 })
    expect(section('people')).toHaveTextContent('Nobody has recorded a result, and nobody is assigned to a test case.')
    expect(section('problems')).toHaveTextContent(NO_PROBLEMS)
  })

  it('lists each failed or blocked test case with its note, and opens it', async () => {
    await show()
    const row = section('problems').querySelector('[data-run-report-problem]') as HTMLElement
    expect(row).toHaveTextContent('Pay by voucher')
    expect(row).toHaveTextContent('Voucher refused')
    expect(row).toHaveTextContent('Tess Tester')
    fireEvent.click(within(row).getByRole('button', { name: 'Pay by voucher' }))
    expect(opened.onOpenCase.mock.calls).toEqual([[runItem(2, '').id]])
  })

  it('compares the runs that were started together, and links to the others', async () => {
    await show({ environments: [
      { run_id: RUN_ID, number: 2, name: 'Run 2', state: 'open', environment_name: 'Chrome', counts: counts() },
      { run_id: 'run-3', number: 3, name: 'Run 3', state: 'closed', environment_name: 'Firefox', counts: counts({ not_run: 0, passed: 4, failed: 0 }) },
    ] })
    expect(section('environments')).toHaveTextContent('These runs were started together, one for each environment.')
    expect(within(section('environments')).getAllByRole('button').map((button) => button.textContent)).toEqual(['Run 3'])
    fireEvent.click(within(section('environments')).getByRole('button', { name: 'Run 3' }))
    expect(opened.onOpenRun.mock.calls).toEqual([['run-3']])
  })

  it('leaves the environments out of a run without one', async () => {
    await show()
    expect(section('environments')).toBeNull()
  })

  it('exports this run, not the whole plan', async () => {
    await show({ run: planRun() })
    fireEvent.click(screen.getByRole('button', { name: /Export/ }))
    const menu = document.body.textContent ?? ''
    expect(menu).toMatch(/Excel/)
    expect(testManagementService.exportPlanResultsUrl(PLAN_ID, 'csv', RUN_ID)).toBe(`/api/v1/test-management/plans/${PLAN_ID}/export/csv?run_id=${RUN_ID}`)
  })

  it('a report that cannot be read says so and can be asked for again', async () => {
    service.getPlanRunReport.mockRejectedValueOnce(refused(500, 'boom')).mockResolvedValue(runReport())
    render(<SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><RunReport runId={RUN_ID} {...opened} /></SWRConfig>)
    fireEvent.click(await screen.findByRole('button', { name: /try again|retry/i }))
    expect(await screen.findByRole('button', { name: /Export/ })).toBeInTheDocument()
  })
})
