/**
 * CaseEditForm: what each control sends (`CaseEditForm.test.tsx` covers the
 * conflict and Title / Steps / Tags / Owner). One PATCH names one field per
 * control; parameters, cleared fields, values outside the vocabulary, and the
 * question a half-made edit asks before the pane leaves.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { useInlineSlot } from '@/components/ui/inPage/useInlineSlot'
import { testCaseEditingService } from '@/services/testCaseEditingService'
import { FOLDERS, PAYMENTS, SIGN_IN } from '@/test/folderFixtures'
import type { ManagedTestCase, ManagedTestCaseUpdateBody } from '@/types/test-management'
import CaseEditForm from './CaseEditForm'

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/hooks/useUserManagement', () => ({
  useProjectMembers: () => ({ data: [
    { id: 'm-1', user_id: 'user-1', project_id: 'p-1', role: 'TESTER', username: 'alice', full_name: 'Alice Tester' },
    { id: 'm-2', user_id: 'user-2', project_id: 'p-1', role: 'QA_LEAD', username: 'priya', full_name: null },
  ] }),
}))
vi.mock('@/services/testCaseEditingService', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/services/testCaseEditingService')>()
  return { ...real, testCaseEditingService: { updateCase: vi.fn(), getCaseFresh: vi.fn(), getCaseHistoryFresh: vi.fn() } }
})

const service = vi.mocked(testCaseEditingService)

function managedCase(overrides: Partial<ManagedTestCase> = {}): ManagedTestCase {
  return {
    id: 'case-1', project_id: 'p-1', title: 'Sign in with SSO', objective: 'Sign in', description: 'The SSO path',
    preconditions: 'A user in the IdP', expected_result: 'Signed in', test_data: 'user=qa', feature_area: 'Auth',
    suite_name: 'Login', test_type: 'functional', priority: 'high', severity: 'major', test_suite_id: null,
    steps: [
      { step_number: 1, action: 'Open the login page', expected_result: 'The SSO button shows' },
      { step_number: 2, action: 'Click SSO', expected_result: 'The IdP opens' },
    ],
    parameters: [{ name: 'pin', value: null, masked: true }, { name: 'region', value: 'eu', masked: false }],
    external_ref: 'testrail:C1', tags: ['smoke'], status: 'active', version: 7, assignee_id: 'user-1', estimated_duration_minutes: 5,
    is_automated: false, automation_status: 'not_automated', ai_generated: false,
    created_at: '2026-10-01T00:00:00Z', updated_at: '2026-10-01T00:00:00Z', ...overrides,
  }
}

function setup(caseItem = managedCase(), folders?: typeof FOLDERS.items) {
  const onCancel = vi.fn()
  const onSaved = vi.fn()
  render(<CaseEditForm caseItem={caseItem} suiteOptions={['Login']} folders={folders} onCancel={onCancel} onSaved={onSaved} />)
  return { onCancel, onSaved }
}

const control = (label: string) => screen.getByLabelText(label)
const type = (label: string, value: string) => fireEvent.change(control(label), { target: { value } })
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const optionsOf = (label: string) => Array.from((control(label) as HTMLSelectElement).options).map((o) => o.text)

/** Save, and answer the one PATCH's changes (its case and version checked here). */
async function savedChanges(): Promise<Omit<ManagedTestCaseUpdateBody, 'expected_version'>> {
  press('Save changes')
  await waitFor(() => expect(service.updateCase).toHaveBeenCalledTimes(1))
  const [id, { expected_version, ...changes }] = service.updateCase.mock.calls[0]
  expect([id, expected_version]).toEqual(['case-1', 7])
  return changes
}

beforeEach(() => {
  vi.clearAllMocks()
  service.updateCase.mockResolvedValue(managedCase({ version: 8 }))
})

describe('CaseEditForm: each control saves its own field and nothing else', () => {
  it.each([
    ['Objective', ' Reach the IdP ', { objective: 'Reach the IdP' }],
    ['Preconditions', 'SSO is on', { preconditions: 'SSO is on' }],
    ['Overall expected result', 'A session', { expected_result: 'A session' }],
    ['Test data', 'user=ops', { test_data: 'user=ops' }],
    ['Step 1 expected result', 'SSO shows', { steps: [
      { step_number: 1, action: 'Open the login page', expected_result: 'SSO shows' },
      { step_number: 2, action: 'Click SSO', expected_result: 'The IdP opens' },
    ] }],
    ['Test type', 'smoke', { test_type: 'smoke' }],
    ['Priority', 'low', { priority: 'low' }],
    ['Severity', 'trivial', { severity: 'trivial' }],
    ['Feature area', 'SSO', { feature_area: 'SSO' }],
    ['Suite', 'Checkout', { suite_name: 'Checkout' }],
    ['External ref', ' testrail:C1234 ', { external_ref: 'testrail:C1234' }],
    ['Estimated duration (min)', '12.6', { estimated_duration_minutes: 13 }],
    ['Automation status', 'in_progress', { automation_status: 'in_progress' }],
  ])('%s', async (label, value, changes) => {
    const { onSaved } = setup()
    type(label, value)
    expect(await savedChanges()).toEqual(changes)
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ version: 8 })))
  })

  it('Automated', async () => {
    setup()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Automated' }))
    expect(await savedChanges()).toEqual({ is_automated: true })
  })

  it('Folder: another one, or none; not offered in a project without folders', async () => {
    const inPayments = managedCase({ folder_id: PAYMENTS, folder_path: 'Shop/Payments' })
    setup(inPayments)
    expect(screen.queryByLabelText('Folder')).toBeNull()
    cleanup()
    setup(inPayments, FOLDERS.items)
    expect(control('Folder')).toHaveValue(PAYMENTS)
    expect(optionsOf('Folder')).toEqual(['No folder', 'Shop', 'Shop / Payments', 'Shop / Payments / Refunds', 'Sign in'])
    type('Folder', SIGN_IN)
    expect(await savedChanges()).toEqual({ folder_id: SIGN_IN })
    cleanup()
    service.updateCase.mockClear()
    setup(inPayments, FOLDERS.items)
    type('Folder', '')
    expect(await savedChanges()).toEqual({ folder_id: null })
  })

  it('a cleared field is cleared on the server, not left out', async () => {
    setup()
    for (const label of ['Objective', 'Description', 'Preconditions', 'Overall expected result', 'Test data', 'Feature area', 'Suite', 'External ref', 'Tags', 'Owner', 'Estimated duration (min)']) type(label, '')
    expect(await savedChanges()).toEqual({
      objective: null, description: null, preconditions: null, expected_result: null, test_data: null,
      feature_area: null, suite_name: null, external_ref: null, tags: [], assignee_id: null, estimated_duration_minutes: null,
    })
  })
})

describe('CaseEditForm: parameters', () => {
  it('adds one, masked as it is typed, and changes another; the stored masked value is left alone', async () => {
    setup()
    type('Parameter 2 value', 'us')
    press('Add parameter')
    type('Parameter 3 name', ' locale ')
    type('Parameter 3 value', 'en-GB')
    expect(control('Parameter 3 value')).toHaveAttribute('type', 'text')
    fireEvent.click(control('Parameter 3 masked'))
    expect(control('Parameter 3 value')).toHaveAttribute('type', 'password')
    // A row without a name is no parameter.
    press('Add parameter')
    type('Parameter 4 value', 'nameless')
    expect(await savedChanges()).toEqual({ parameters: [
      { name: 'pin', value: null, masked: true },
      { name: 'region', value: 'us', masked: false },
      { name: 'locale', value: 'en-GB', masked: true },
    ] })
  })

  it('removes the row whose bin was pressed, and shows a value once it is unmasked', async () => {
    setup(managedCase({ parameters: [
      { name: 'region', value: 'eu', masked: false },
      { name: 'pin', value: null, masked: true, mode: 'hidden' },
      { name: 'tier', value: 'gold', masked: false },
    ] }))
    press('Remove parameter 1')
    expect(control('Parameter 1 value')).toHaveAttribute('placeholder', 'Unchanged (masked)')
    fireEvent.click(control('Parameter 1 masked'))
    type('Parameter 1 value', '0000')
    expect(control('Parameter 1 value')).toHaveAttribute('type', 'text')
    expect(await savedChanges()).toEqual({ parameters: [
      // `mode: hidden` goes too, or the server would keep masking it.
      { name: 'pin', value: '0000', masked: false },
      { name: 'tier', value: 'gold', masked: false },
    ] })
  })

  // The server keeps a masked value by the parameter's NAME (`merge_masked_parameters`).
  it('a renamed masked parameter does not claim to keep its value', () => {
    setup()
    type('Parameter 1 name', 'pin code')
    expect(control('Parameter 1 value')).not.toHaveAttribute('placeholder', 'Unchanged (masked)')
    expect(control('Parameter 1 value')).toHaveAttribute('placeholder', 'Type the value again')
    // The name is saved without the spaces around it.
    type('Parameter 1 name', ' pin ')
    expect(control('Parameter 1 value')).toHaveAttribute('placeholder', 'Unchanged (masked)')
  })

  it.each([
    { change: 'renamed', act: () => type('Parameter 1 name', ' pin code '), name: 'pin code', masked: true },
    { change: 'unmasked', act: () => fireEvent.click(control('Parameter 1 masked')), name: 'pin', masked: false },
  ])('a $change masked parameter is not saved without its value, which would be lost', async ({ act: change, name, masked }) => {
    setup()
    change()
    press('Save changes')
    expect(screen.getByText(`Type the value of "${name}" again. A masked value is kept only while its name and its mask stay the same.`)).toBeInTheDocument()
    expect(service.updateCase).not.toHaveBeenCalled()
    type('Parameter 1 value', '0000')
    expect((await savedChanges()).parameters?.[0]).toEqual({ name, value: '0000', masked })
    expect(screen.queryByText(/Type the value of/)).toBeNull()
  })

  it('a new masked parameter may have no value; one without a name is removed', async () => {
    setup()
    type('Parameter 1 name', '')
    press('Add parameter')
    type('Parameter 3 name', 'token')
    fireEvent.click(control('Parameter 3 masked'))
    expect(control('Parameter 3 value')).toHaveAttribute('placeholder', 'Masked value')
    expect((await savedChanges()).parameters).toEqual([
      { name: 'region', value: 'eu', masked: false }, { name: 'token', value: null, masked: true },
    ])
  })
})

describe('CaseEditForm: values the form does not offer', () => {
  it('an older type, priority or automation status is shown as it is and never rewritten', async () => {
    setup(managedCase({ test_type: 'exploratory', priority: 'p1', automation_status: 'planned_later' }))
    expect(control('Test type')).toHaveDisplayValue('Exploratory')
    expect(control('Priority')).toHaveDisplayValue('P1')
    expect(control('Automation status')).toHaveDisplayValue('Planned later')
    expect(optionsOf('Priority')).toEqual(['Critical', 'High', 'Medium', 'Low', 'P1'])
    type('Objective', 'Other')
    expect(await savedChanges()).toEqual({ objective: 'Other' })
  })

  it.each([
    ['Dana Left', 'Dana Left'],
    ['  ', 'Current owner'],
    [null, 'Current owner'],
  ])('an owner who left the project (%s) stays the owner, shown as "%s"', async (owner, shown) => {
    setup(managedCase({ assignee_id: 'user-9', owner }))
    expect(control('Owner')).toHaveDisplayValue(shown)
    expect(optionsOf('Owner')).toEqual(['Unassigned', shown, 'Alice Tester', 'priya'])
    type('Objective', 'Other')
    expect(await savedChanges()).toEqual({ objective: 'Other' })
  })
})

describe('CaseEditForm: while it saves, and before the pane leaves', () => {
  it('sends once and cannot be closed until the answer', async () => {
    let answer: (saved: ManagedTestCase) => void = () => undefined
    service.updateCase.mockReturnValueOnce(new Promise((resolve) => { answer = resolve }))
    const { onCancel, onSaved } = setup()
    type('Objective', 'Other')
    press('Save changes')
    const saving = screen.getByRole('button', { name: /Saving…/ })
    expect(saving).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
    fireEvent.keyDown(control('Objective'), { key: 'Escape' })
    expect(onCancel).not.toHaveBeenCalled()
    await act(async () => answer(managedCase({ version: 8 })))
    expect(onSaved).toHaveBeenCalledTimes(1)
    expect(service.updateCase).toHaveBeenCalledTimes(1)
  })

  it('Save over an unanswered conflict still names the old version: it cannot overwrite', async () => {
    service.updateCase.mockReset().mockRejectedValue({ response: { status: 409, data: { detail: { current_version: 9, expected_version: 7, message: 'stale' } } } })
    service.getCaseFresh.mockResolvedValue(managedCase({ version: 9, priority: 'critical' }))
    service.getCaseHistoryFresh.mockResolvedValue([])
    const { onSaved } = setup()
    type('Objective', 'Other')
    press('Save changes')
    await screen.findByRole('button', { name: 'Reload theirs' })
    press('Save changes')
    await waitFor(() => expect(service.getCaseFresh).toHaveBeenCalledTimes(2))
    await screen.findByRole('button', { name: 'Keep editing' })
    expect(service.updateCase.mock.calls).toEqual([
      ['case-1', { expected_version: 7, objective: 'Other' }],
      ['case-1', { expected_version: 7, objective: 'Other' }],
    ])
    expect(onSaved).not.toHaveBeenCalled()
  })

  const onLeave = vi.fn()
  /** The case pane's part: the form sits in its slot, and leaving asks that slot. */
  function Pane() {
    const slot = useInlineSlot<'edit'>()
    return (
      <>
        <button type="button" onClick={() => slot.open('edit')}>Edit</button>
        <button type="button" onClick={() => slot.guard(onLeave)}>Next case</button>
        {slot.openKey === 'edit' && <CaseEditForm caseItem={managedCase()} suiteOptions={[]} slot={slot} onCancel={slot.close} onSaved={vi.fn()} />}
      </>
    )
  }

  it.each([
    'Add step', 'Move step 2 up', 'Move step 1 down', 'Remove step 1', 'Add parameter', 'Remove parameter 1',
  ])('"%s" alone is an edit: leaving asks before it is lost', (name) => {
    render(<Pane />)
    press('Edit')
    press(name)
    press('Next case')
    expect(onLeave).not.toHaveBeenCalled()
    const form = screen.getByRole('region', { name: 'Edit test case' })
    expect(within(form).getByText(/Discard your changes/)).toHaveTextContent('Discard your changes to "Edit test case"?')
    fireEvent.click(within(form).getByRole('button', { name: 'Discard changes' }))
    expect(onLeave).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('region', { name: 'Edit test case' })).toBeNull()
  })

  it('an untouched form is left without a question', () => {
    render(<Pane />)
    press('Edit')
    press('Next case')
    expect(onLeave).toHaveBeenCalledTimes(1)
  })
})
