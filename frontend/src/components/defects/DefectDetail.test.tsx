/**
 * Issue 994: a defect's detail names its linked test, run and cluster, each
 * with a link to it, and offers "Open in Failures" on the failure's group. A
 * part the defect does not have is said in words, never drawn as a link.
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { DefectItem } from '@/types/analytics'
import DefectDetail from './DefectDetail'

const defect = (over: Partial<DefectItem> = {}): DefectItem => ({
  id: 'd-1', project_id: 'p-1', title: 'Pay times out', test_name: 'test_pay', suite_name: 'Checkout',
  resolution_status: 'OPEN', created_at: '2026-10-15T00:00:00Z',
  test_case_id: 'case-1', run_id: 'run-1', run_build_number: 'main-412', cluster_id: 'cl_001',
  cluster_label: 'Gateway timeouts', cluster_size: 7, error_signature: 'timeouterror: gateway took # ms',
  ...over,
} as DefectItem)

function open(item: DefectItem, onClose = vi.fn()) {
  render(<MemoryRouter><DefectDetail defect={item} title="Pay times out" onClose={onClose} /></MemoryRouter>)
  return { detail: screen.getByRole('region', { name: 'Defect details' }), onClose }
}
const fact = (detail: HTMLElement, label: string) => detail.querySelector(`[data-defect-fact="${label}"]`) as HTMLElement

describe('DefectDetail', () => {
  it('links the test result, the run, the run\'s analysis and the failure group', () => {
    const { detail } = open(defect())
    expect(detail).toHaveTextContent('Pay times out')
    const test = fact(detail, 'Linked test')
    expect(test).toHaveTextContent('test_pay')
    expect(test).toHaveTextContent('Checkout')
    expect(within(test).getByRole('link', { name: 'Open test result' })).toHaveAttribute('href', '/runs/run-1/tests/case-1')
    const run = fact(detail, 'Run')
    expect(run).toHaveTextContent('main-412')
    expect(within(run).getByRole('link', { name: 'Open run' })).toHaveAttribute('href', '/runs/run-1')
    const cluster = fact(detail, 'Cluster')
    expect(cluster).toHaveTextContent('Gateway timeouts')
    expect(cluster).toHaveTextContent('cl_001 · 7 tests')
    expect(within(cluster).getByRole('link', { name: "Open the run's analysis" })).toHaveAttribute('href', '/runs/run-1?tab=analysis')
    expect(within(detail).getByRole('link', { name: 'Open in Failures' })).toHaveAttribute(
      'href', '/failures?rows=by%7Efailures-groups&rows=error_signature%7Etimeouterror%3A+gateway+took+%23+ms',
    )
  })

  it('a build that is only a number reads as a build; one test is "1 test"', () => {
    const { detail } = open(defect({ run_build_number: '413', cluster_size: 1, cluster_label: null }))
    expect(fact(detail, 'Run')).toHaveTextContent('Build 413')
    expect(fact(detail, 'Cluster')).toHaveTextContent('Failure cluster')
    expect(fact(detail, 'Cluster')).toHaveTextContent('cl_001 · 1 test')
  })

  it('a defect promoted from a cluster has a run and a cluster but no test and no failure group', () => {
    const { detail } = open(defect({ test_name: undefined, suite_name: undefined, test_case_id: null, error_signature: null }))
    expect(fact(detail, 'Linked test')).toHaveTextContent('No failed test is linked to this defect.')
    expect(within(fact(detail, 'Run')).getByRole('link', { name: 'Open run' })).toBeInTheDocument()
    expect(within(detail).queryByRole('link', { name: 'Open in Failures' })).toBeNull()
    expect(detail).toHaveTextContent('No failed test is linked, so there is no failure group to open in Failures.')
  })

  it('a linked failure with no error message says why there is no failure group', () => {
    const { detail } = open(defect({ error_signature: null }))
    expect(within(detail).queryByRole('link', { name: 'Open in Failures' })).toBeNull()
    expect(detail).toHaveTextContent('The linked failure has no error message, so there is no failure group to open in Failures.')
  })

  it('a hand-made defect with nothing linked says so for each part and draws no link', () => {
    const { detail } = open(defect({
      test_name: undefined, suite_name: undefined, test_case_id: null, run_id: null, run_build_number: null, cluster_id: null,
      cluster_label: null, cluster_size: null, error_signature: null,
    }))
    expect(fact(detail, 'Run')).toHaveTextContent('No run is recorded for this defect.')
    expect(fact(detail, 'Cluster')).toHaveTextContent('Not promoted from a failure cluster.')
    expect(within(detail).queryAllByRole('link')).toEqual([])
  })

  it('a row from a server that sends no evidence says that, not "nothing linked"', () => {
    const { detail } = open({ id: 'd-1', title: 'Old', resolution_status: 'OPEN', created_at: '2026-10-15T00:00:00Z' } as DefectItem)
    expect(detail).toHaveTextContent('This server does not say which test, run or cluster this defect came from.')
    expect(detail).not.toHaveTextContent('No failed test is linked')
  })

  it('Close closes it', () => {
    const { detail, onClose } = open(defect())
    fireEvent.click(within(detail).getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })
})
