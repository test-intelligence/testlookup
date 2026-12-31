/** TM-6 L2: shared steps among the steps of a form. The real service and SWR hook run; only `services/http` is mocked. */
import { useState } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { LOGIN_DETAIL, LOGIN_ID, LOGIN_STEPS, LOGIN_USE, LONGER_STEPS, SHARED_LIST, from, numbered, step } from '@/test/sharedStepsFixtures'
import type { SharedStepUse } from '@/types/test-library'
import type { TestStep } from '@/types/test-management'
import CaseSteps from './CaseSteps'
import StepsEditor from './StepsEditor'
import { CaseContentContext } from './caseContent'
import { REMOVED_TEXT } from './sharedStepsModel'
import { stepForms, stepsBody } from './stepsModel'

const { http } = vi.hoisted(() => ({ http: { getData: vi.fn() } }))
vi.mock('@/services/http', () => ({ getData: (...a: unknown[]) => http.getData(...a), postData: vi.fn(), patchData: vi.fn(), deleteData: vi.fn() }))

const PATH = '/api/v1/test-management/shared-steps'
const onButton = vi.fn()
const SAVED = numbered([step(1, 'Pay'), ...from(LOGIN_STEPS)])

function Form({ steps, uses, canShare, columns, projectId = 'project-1' }: { steps: TestStep[]; uses?: SharedStepUse[]; canShare?: boolean; columns?: 1 | 2; projectId?: string | null }) {
  const [rows, setRows] = useState(() => stepForms(steps, uses))
  return (
    <>
      <StepsEditor projectId={projectId} steps={rows} onChange={(change) => setRows(change)} onButton={onButton} canShare={canShare} columns={columns} />
      <output>{JSON.stringify(stepsBody(rows))}</output>
    </>
  )
}
function show(props: Parameters<typeof Form>[0], sharedSteps = true) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <CaseContentContext.Provider value={{ sharedSteps, files: false }}><Form {...props} /></CaseContentContext.Provider>
    </SWRConfig>,
  )
}
const body = (): TestStep[] => JSON.parse(screen.getByRole('status').textContent ?? '')
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const picker = () => screen.findByRole('combobox', { name: 'Add shared steps' })

beforeEach(() => {
  vi.clearAllMocks()
  http.getData.mockImplementation((url: string) => Promise.resolve(url === PATH ? SHARED_LIST : LOGIN_DETAIL))
})

describe('shared steps in a form', () => {
  it('are chosen from the list, with the steps of the version there is now', async () => {
    show({ steps: [] })
    const select = await picker()
    expect(Array.from((select as HTMLSelectElement).options).map((one) => one.text)).toEqual(['Add shared steps…', 'Log in (3 steps)', 'Log out (1 step)'])
    fireEvent.change(select, { target: { value: LOGIN_ID } })
    await waitFor(() => expect(body()).toEqual(from(LONGER_STEPS, LOGIN_ID, 3)))
    expect(onButton).toHaveBeenCalledTimes(1)
    expect(http.getData).toHaveBeenCalledWith(`${PATH}/${LOGIN_ID}`, { suppressToast: true })
    expect(document.querySelector('[data-edit-shared="Log in"]')).toHaveTextContent('Log in · shared steps, version 3')
  })

  it('read as they are: no field to type in, and they move and go as one', () => {
    show({ steps: SAVED, uses: [LOGIN_USE] })
    expect(screen.getAllByRole('textbox')).toHaveLength(2)
    press('Move shared steps Log in up')
    expect(body().map((one) => one.action)).toEqual(['Open the sign-in page', 'Sign in', 'Pay'])
    expect(screen.getByRole('button', { name: 'Move shared steps Log in up' })).toBeDisabled()
    press('Remove shared steps Log in')
    expect(body()).toEqual([step(1, 'Pay')])
  })

  it('take the newest version where there is one', async () => {
    show({ steps: SAVED, uses: [LOGIN_USE] })
    press('Update to version 3')
    await waitFor(() => expect(body()).toEqual(numbered([step(1, 'Pay'), ...from(LONGER_STEPS, LOGIN_ID, 3)])))
    expect(screen.queryByRole('button', { name: /^Update to/ })).toBeNull()
  })

  it('become the test case’s own, and can then be typed over', () => {
    show({ steps: SAVED, uses: [LOGIN_USE] })
    press('Unlink shared steps Log in')
    expect(body()).toEqual(numbered([step(1, 'Pay'), ...LOGIN_STEPS]))
    fireEvent.change(screen.getByLabelText('Step 3 action'), { target: { value: 'Sign in as Ada' } })
    expect(body()[2].action).toBe('Sign in as Ada')
  })

  it('that were deleted say so and offer no newer version', () => {
    show({ steps: SAVED, uses: [{ ...LOGIN_USE, removed: true }] })
    expect(screen.getByText(REMOVED_TEXT)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Update to/ })).toBeNull()
  })

  it('that cannot be read leave the form as it is, with the reason', async () => {
    http.getData.mockImplementation((url: string) => (
      url === PATH ? Promise.resolve(SHARED_LIST) : Promise.reject({ isAxiosError: true, response: { status: 404, data: { detail: 'Shared steps not found' } } })
    ))
    show({ steps: [step(1, 'Pay')] })
    fireEvent.change(await picker(), { target: { value: LOGIN_ID } })
    expect(await screen.findByRole('alert')).toHaveTextContent('Shared steps not found')
    expect(body()).toEqual([step(1, 'Pay')])
    expect(onButton).not.toHaveBeenCalled()
  })

  it('are not offered in a project that has none', async () => {
    http.getData.mockResolvedValue({ ...SHARED_LIST, items: [] })
    show({ steps: [] })
    await waitFor(() => expect(http.getData).toHaveBeenCalledTimes(1))
    await act(async () => {})
    expect(screen.queryByRole('combobox')).toBeNull()
  })

  it.each([
    ['while they are off', { steps: [] }, false], ['in shared steps themselves', { steps: [], canShare: false }, true], ['without a project', { steps: [], projectId: null }, true],
  ] as const)('are not offered, and not asked for, %s', (_when, props, on) => {
    show({ ...props, steps: [] }, on)
    expect(screen.getByRole('button', { name: 'Add step' })).toBeInTheDocument()
    expect(screen.queryByRole('combobox')).toBeNull()
    expect(http.getData).not.toHaveBeenCalled()
  })
})

describe('a step of several lines, as a feature file has them', () => {
  const TABLE = 'Given these items\n| tea  | 3.50 |\n| milk | 1.20 |'

  it.each([1, 2] as const)('keeps its lines while it is edited, in %i column(s)', (columns) => {
    show({ steps: [step(1, TABLE), step(2, 'Pay')], columns })
    const action = screen.getByLabelText('Step 1 action')
    expect(action).toHaveValue(TABLE)
    fireEvent.change(action, { target: { value: `${TABLE}\n| jam  | 2.00 |` } })
    expect(body()[0].action).toBe(`${TABLE}\n| jam  | 2.00 |`)
    // It stays the same box when its last line break goes.
    fireEvent.change(action, { target: { value: 'Given tea' } })
    expect(screen.getByLabelText('Step 1 action')).toBe(action)
    expect(body()[0].action).toBe('Given tea')
  })

  it('is typed in one line where it has one', () => {
    show({ steps: [step(1, 'Pay')], columns: 2 })
    expect(screen.getByLabelText('Step 1 action').tagName).toBe('INPUT')
  })

  it('reads with its lines and its spaces', () => {
    render(<MemoryRouter><CaseSteps steps={[step(1, TABLE)]} /></MemoryRouter>)
    expect(screen.getByText((_text, element) => element?.textContent === TABLE)).toHaveClass('whitespace-pre-wrap')
  })
})

describe('the steps of a test case, to read', () => {
  const read = (steps: TestStep[], uses?: SharedStepUse[]) => render(<MemoryRouter><CaseSteps steps={steps} uses={uses} /></MemoryRouter>)
  const frames = () => Array.from(document.querySelectorAll('[data-shared-steps]'))

  it('have shared steps in a frame with their name, version and a link', () => {
    read(SAVED, [LOGIN_USE])
    expect(frames()).toHaveLength(1)
    expect(document.querySelector('[data-shared-label]')).toHaveTextContent('Log in · shared steps, version 1 · version 3 is available')
    expect(screen.getByRole('link', { name: 'Log in' })).toHaveAttribute('href', `/test-management?tab=shared-steps&shared=${LOGIN_ID}`)
    expect(frames()[0]).toHaveTextContent('#2')
    expect(frames()[0]).not.toHaveTextContent('Pay')
  })

  it('say when the shared steps were deleted, without a link', () => {
    read(SAVED, [{ ...LOGIN_USE, removed: true }])
    expect(document.querySelector('[data-shared-label]')).toHaveTextContent('Log in · shared steps, version 1 · deleted')
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('have no frame without shared steps', () => {
    read([step(1, 'Pay'), step(2, 'Read')])
    expect(frames()).toEqual([])
    expect(document.body).toHaveTextContent('#1ActionPay')
  })
})
