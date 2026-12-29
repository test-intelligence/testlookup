/**
 * TM-8 W4: who may delete a plan, what the question says, and a refusal in
 * the server's own words with a way to archive the plan from there.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import toast from 'react-hot-toast'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const role = vi.hoisted(() => ({ lead: true, here: true }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({ isQaLead: role.lead, hasRole: () => role.lead }) }))
vi.mock('@/hooks/useRoleInProject', () => ({
  useRoleInProject: (_min: string, _project: string, held: boolean) => ({ holds: held && role.here, waiting: false, lowerHere: false }),
}))
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/services/testManagementService', () => ({ testManagementService: { deletePlan: vi.fn(), archivePlan: vi.fn() } }))

import { testManagementService } from '@/services/testManagementService'
import type { TestPlan } from '@/types/test-management'
import { PlanDeleteButton, PlanDeletePanel } from './PlanDelete'

const service = vi.mocked(testManagementService)
const PLAN = { id: 'plan-1', project_id: 'project-1', name: 'Sprint 42', status: 'active', executed_cases: 0 } as TestPlan
const SENTENCE = '"Sprint 42" has recorded results, so it cannot be deleted. Archive it instead.'
const refused = (status: number, detail: string) => Object.assign(new Error('no'), { response: { status, data: { detail } } })
const gone = vi.fn()
const changed = vi.fn()

function Plan({ plan = PLAN }: { plan?: TestPlan }) {
  const [asking, setAsking] = useState(false)
  return (
    <>
      <PlanDeleteButton plan={plan} asking={asking} onAsk={() => setAsking(true)} />
      {asking && <PlanDeletePanel plan={plan} onDeleted={gone} onChanged={changed} onCancel={() => setAsking(false)} />}
    </>
  )
}
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

beforeEach(() => {
  vi.resetAllMocks()
  role.lead = true
  role.here = true
})

describe('deleting a plan', () => {
  it('asks first and sends one request', async () => {
    service.deletePlan.mockResolvedValue(undefined)
    render(<Plan />)
    press('Delete')
    expect(screen.getByText(/Its runs and its history go with it/)).toBeInTheDocument()
    expect(service.deletePlan).not.toHaveBeenCalled()
    press('Delete plan')
    await waitFor(() => expect(gone).toHaveBeenCalledOnce())
    expect(service.deletePlan).toHaveBeenCalledExactlyOnceWith('plan-1')
    expect(toast.success).toHaveBeenCalledExactlyOnceWith('Sprint 42 deleted')
  })

  it.each([
    ['a tester', () => { role.lead = false }, PLAN],
    ['a QA lead who is not one in this project', () => { role.here = false }, PLAN],
    ['a plan that shows results', () => undefined, { ...PLAN, executed_cases: 1 } as TestPlan],
  ])('is not offered to %s', (_who, arrange, plan) => {
    arrange()
    render(<Plan plan={plan} />)
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
  })

  it('says why a plan with older results stays, and archives it from there', async () => {
    service.deletePlan.mockRejectedValue(refused(409, SENTENCE))
    service.archivePlan.mockResolvedValue(PLAN)
    render(<Plan />)
    press('Delete')
    press('Delete plan')
    expect(await screen.findByText(SENTENCE)).toBeInTheDocument()
    expect(gone).not.toHaveBeenCalled()
    expect(toast.error).not.toHaveBeenCalled()
    press('Archive plan')
    await waitFor(() => expect(changed).toHaveBeenCalledOnce())
    expect(service.archivePlan).toHaveBeenCalledExactlyOnceWith('plan-1')
    expect(service.deletePlan).toHaveBeenCalledOnce()
    expect(toast.success).toHaveBeenCalledExactlyOnceWith('Sprint 42 archived')
  })

  it('does not offer to archive an archived plan', async () => {
    const sentence = '"Sprint 42" has recorded results, so it cannot be deleted.'
    service.deletePlan.mockRejectedValue(refused(409, sentence))
    render(<Plan plan={{ ...PLAN, status: 'archived' } as TestPlan} />)
    press('Delete')
    press('Delete plan')
    await waitFor(() => expect(toast.error).toHaveBeenCalledExactlyOnceWith(sentence))
    expect(screen.queryByRole('button', { name: 'Archive plan' })).toBeNull()
  })

  it('shows another refusal once and lets the person try again', async () => {
    service.deletePlan.mockRejectedValue(refused(404, 'Test plan not found'))
    render(<Plan />)
    press('Delete')
    press('Delete plan')
    await waitFor(() => expect(toast.error).toHaveBeenCalledExactlyOnceWith('Test plan not found'))
    expect(screen.getByRole('button', { name: 'Delete plan' })).toBeEnabled()
  })
})
