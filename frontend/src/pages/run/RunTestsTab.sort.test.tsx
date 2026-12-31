/**
 * Issue 982: sorting the run's Tests tab asks the SERVER for the order, over the whole run.
 *
 * The tab reads 25 tests to a page. It used to sort the page it held, so on a 60-test run "sort by Duration" put
 * the slowest test of the page first and left the slowest test of the run on another page. These tests hold a
 * small server that sorts all 60 before it cuts the page, like the route (`?sort=`, `?order=`,
 * backend/tests/routers/test_run_tests_listing_sort_routes.py).
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { useState } from 'react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { TestRun } from '@/types/runs'
import RunTestsTab from './RunTestsTab'

const { useTestCases } = vi.hoisted(() => ({ useTestCases: vi.fn() }))
vi.mock('@/hooks/useRuns', () => ({
  useTestCases,
  useRunAttribution: () => ({ data: undefined, mutate: vi.fn() }),
}))
vi.mock('@/pages/testCase/TestCaseBody', () => ({ default: () => <div data-testid="test-case-body" /> }))

const RUN = { id: 'r1', total_tests: 60, passed_tests: 54, failed_tests: 6, broken_tests: 0, skipped_tests: 0 } as unknown as TestRun

interface Row { id: string; test_name: string; suite_name: string; status: string; duration_ms: number | null; failure_category: string | null }
/** 60 tests; `t57` is the slowest by far and passes, so the default order has it on page 3. */
const ALL: Row[] = Array.from({ length: 60 }, (_, n) => ({
  id: `tc-${n}`,
  test_name: `t${String(n).padStart(2, '0')}`,
  suite_name: n % 2 ? 'Cart' : 'Checkout',
  status: n % 10 === 0 ? 'FAILED' : 'PASSED',
  duration_ms: n === 57 ? 90_000 : 100 + n,
  failure_category: null,
}))

type Params = { page: number; size: number; sort?: keyof Row; order?: 'asc' | 'desc' }
/** The route's ordering: the chosen column, or status then name; then the page is cut. */
function serve({ page, size, sort, order }: Params) {
  const by = (key: keyof Row) => (a: Row, b: Row) => String(a[key]).localeCompare(String(b[key]), undefined, { numeric: true })
  const rows = [...ALL].sort(sort ? by(sort) : (a, b) => by('status')(a, b) || by('test_name')(a, b))
  if (sort && order === 'desc') rows.reverse()
  return { items: rows.slice((page - 1) * size, page * size), total: rows.length, pages: Math.ceil(rows.length / size) }
}

function Tab({ startPage = 1 }: { startPage?: number }) {
  const [page, setPage] = useState(startPage)
  return (
    <MemoryRouter>
      <output data-testid="page">{page}</output>
      <RunTestsTab runId="r1" run={RUN} statusFilter="" suiteFilter="" page={page} onStatusFilter={vi.fn()} onSuiteFilter={vi.fn()} onPage={setPage} />
    </MemoryRouter>
  )
}

const names = () => within(screen.getByRole('table')).getAllByRole('row').slice(1).map((row) => within(row).getAllByRole('cell')[0].textContent)
const sortBy = (label: string) => fireEvent.click(screen.getByRole('button', { name: new RegExp(`^${label}`) }))
const lastParams = () => useTestCases.mock.calls[useTestCases.mock.calls.length - 1]?.[1] as Params

beforeEach(() => {
  useTestCases.mockReset()
  useTestCases.mockImplementation((_runId: string, params: Params) => ({ data: serve(params), isLoading: false, error: undefined }))
})

describe('RunTestsTab: the sort is over the whole run', () => {
  it('unsorted, the slowest test of the run is not on page 1 (the control)', () => {
    render(<Tab />)
    expect(names()).toHaveLength(25)
    expect(names().some((name) => name?.includes('t57'))).toBe(false)
    expect(lastParams()).toEqual({ page: 1, size: 25 })
  })

  it('Duration: one click asks the server for the slowest first, and the slowest test of the run leads page 1', () => {
    render(<Tab />)
    sortBy('Duration')
    expect(lastParams()).toEqual({ page: 1, size: 25, sort: 'duration_ms', order: 'desc' })
    expect(names()[0]).toContain('t57')
    // A second click turns it round: the fastest first.
    sortBy('Duration')
    expect(lastParams()).toEqual({ page: 1, size: 25, sort: 'duration_ms', order: 'asc' })
    expect(names()[0]).toContain('t00')
  })

  it('Status and Test Name ask for ascending first; the rows are shown in the order the server sent', () => {
    render(<Tab />)
    sortBy('Status')
    expect(lastParams()).toEqual({ page: 1, size: 25, sort: 'status', order: 'asc' })
    sortBy('Test Name')
    expect(lastParams()).toEqual({ page: 1, size: 25, sort: 'test_name', order: 'asc' })
    expect(names().slice(0, 3).map((name) => name?.slice(0, 3))).toEqual(['t00', 't01', 't02'])
    sortBy('Test Name')
    expect(names()[0]).toContain('t59')
  })

  it('a new order starts at its first page', () => {
    render(<Tab startPage={3} />)
    expect(screen.getByTestId('page')).toHaveTextContent('3')
    sortBy('Duration')
    expect(screen.getByTestId('page')).toHaveTextContent('1')
    expect(lastParams()).toEqual({ page: 1, size: 25, sort: 'duration_ms', order: 'desc' })
  })
})
