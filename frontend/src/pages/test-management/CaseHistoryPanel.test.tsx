/**
 * W28 TCM-04: the History tab — the cards, who and what, Compare with
 * current, and Restore asked in the card (one request; three answers).
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ManagedTestCase, TestCaseVersion } from '@/types/test-management'

const restoreVersion = vi.fn()
const labelVersion = vi.fn()
const toastSuccess = vi.fn()

// Its own read, tested in signing.test.tsx.
vi.mock('@/components/testManagement/SignatureList', () => ({ default: () => null }))
vi.mock('@/services/testCaseEditingService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/testCaseEditingService')>()
  return { ...actual, testCaseEditingService: {
    restoreVersion: (...args: unknown[]) => restoreVersion(...args),
    labelVersion: (...args: unknown[]) => labelVersion(...args),
  } }
})
vi.mock('react-hot-toast', () => ({ default: Object.assign(vi.fn(), { success: (...a: unknown[]) => toastSuccess(...a), error: vi.fn() }) }))

vi.mock('@/hooks/useTestCaseFields', () => ({ useTestCaseFields: vi.fn(() => ({ data: undefined })) }))

import { useTestCaseFields } from '@/hooks/useTestCaseFields'
import { FIELD_LIST, PRIYA } from '@/test/caseFieldFixtures'
import CaseHistoryPanel from './CaseHistoryPanel'
import CaseVersionLabel from './CaseVersionLabel'

const STEP = (n: number, action: string, expected_result?: string) => ({ step_number: n, action, expected_result })

function version(n: number, over: Partial<TestCaseVersion> = {}): TestCaseVersion {
  return {
    id: `ver-${n}`, test_case_id: 'tc-1', version: n, title: 'Login works', description: 'Signs in', preconditions: '',
    steps: [STEP(1, 'Open /login', 'The form shows')], parameters: [], expected_result: 'Signed in', test_type: 'functional',
    priority: 'medium', severity: 'major', suite_name: 'Smoke', tags: ['smoke'], is_automated: false,
    automation_status: 'not_automated', status: 'active', change_type: 'updated', created_at: '2026-10-10T10:00:00Z',
    source: 'person', assignee_id: null, changed_by_id: 'u-priya', changed_by_name: 'Priya Shah', executions: [],
    ...over,
  }
}

const V1 = version(1, {
  change_type: 'created', source: 'ai', changed_by_id: undefined, changed_by_name: null, status: 'draft',
  title: 'Login', steps: [STEP(1, 'Open /login', 'Form')], changed_fields: ['title', 'steps'],
  executions: [{ plan_id: 'pl-1', plan_name: 'Release 4.2', item_id: 'it-1', execution_status: 'passed', executed_at: '2026-10-11T09:00:00Z' }],
})
const V2 = version(2, {
  change_type: 'status_changed', source: 'api', changed_by_name: 'CI key', status: 'active',
  title: 'Login', steps: [STEP(1, 'Open /login', 'Form')], change_summary: 'Activated by the pipeline',
})
const V3 = version(3, {
  title: 'Login works', change_summary: 'Clearer steps',
  steps: [STEP(1, 'Open /sign-in', 'The form shows'), STEP(2, 'Submit valid credentials', 'The dashboard shows')],
  parameters: [{ name: 'token', value: null, masked: true }], changed_fields: ['title', 'steps', 'parameters'],
})
const VERSIONS = [V3, V1, V2] // any order: the panel sorts newest first

const CASE: ManagedTestCase = {
  id: 'tc-1', project_id: 'p-1', title: 'Login works', description: 'Signs in', preconditions: '',
  steps: V3.steps, parameters: [{ name: 'token', value: null, masked: true }], expected_result: 'Signed in',
  test_type: 'functional', priority: 'medium', severity: 'major', suite_name: 'Smoke', tags: ['smoke'],
  test_suite_id: null, status: 'active', version: 3, is_automated: false, automation_status: 'not_automated',
  ai_generated: true, created_at: '2026-10-10T10:00:00Z', updated_at: '2026-10-12T10:00:00Z', source: 'managed',
}

function renderPanel(over: Partial<React.ComponentProps<typeof CaseHistoryPanel>> = {}) {
  const props: React.ComponentProps<typeof CaseHistoryPanel> = {
    caseItem: CASE, versions: VERSIONS, isLoading: false, canRestore: true, onRestored: vi.fn(), onStale: vi.fn(), ...over,
  }
  render(<CaseHistoryPanel {...props} />)
  return props
}

const card = (n: number) => document.querySelector(`[data-history-version="${n}"]`) as HTMLElement
const lines = (el: Element | null) => Array.from(el?.querySelectorAll('li') ?? []).map((li) => li.textContent)

describe("the project's own fields (TM-6 L3)", () => {
  it('names each by the project, a removed one too, and a person by name', () => {
    vi.mocked(useTestCaseFields).mockReturnValue({ data: FIELD_LIST } as unknown as ReturnType<typeof useTestCaseFields>)
    const before = version(1, { custom_fields: { browser: 'Chrome', zone: 'A', platforms: ['Web'] } })
    const after = version(2, {
      custom_fields: { browser: 'Firefox', signed_by: PRIYA, platforms: ['Web', 'iOS'] }, custom_field_people: { [PRIYA]: 'Priya Shah' },
      changed_fields: ['custom_fields'],
    })
    renderPanel({ caseItem: { ...CASE, version: 2, custom_fields: after.custom_fields }, versions: [after, before] })
    expect(vi.mocked(useTestCaseFields)).toHaveBeenLastCalledWith('p-1', true)
    expect(lines(card(2))).toEqual([
      'Browser: Chrome → Firefox', 'Platforms: Web → Web, iOS', 'Signed by: — → Priya Shah', 'Zone: A → —',
    ])
  })

  it('reads no field list for a case that never had a value', () => {
    vi.mocked(useTestCaseFields).mockClear()
    renderPanel()
    for (const [, enabled] of vi.mocked(useTestCaseFields).mock.calls) expect(enabled).toBe(false)
  })
})

describe('CaseHistoryPanel', () => {
  beforeEach(() => {
    restoreVersion.mockReset()
    toastSuccess.mockReset()
  })

  it('loading shows the spinner; no versions shows the empty state', () => {
    const { unmount } = render(<CaseHistoryPanel caseItem={CASE} versions={undefined} isLoading canRestore onRestored={vi.fn()} onStale={vi.fn()} />)
    expect(document.querySelector('[data-history-version]')).toBeNull()
    expect(screen.queryByText('No history yet')).toBeNull()
    unmount()
    renderPanel({ versions: [] })
    expect(screen.getByText('No history yet')).toBeInTheDocument()
  })

  it('one card per version, newest first, with the change type, who, and the AI / API chips', () => {
    renderPanel()
    const cards = Array.from(document.querySelectorAll('[data-history-version]')).map((el) => el.getAttribute('data-history-version'))
    expect(cards).toEqual(['3', '2', '1'])
    expect(within(card(3)).getByText('v3 — updated')).toBeInTheDocument()
    expect(within(card(3)).getByText('by Priya Shah')).toBeInTheDocument()
    expect(card(3).querySelector('[data-history-source]')).toBeNull()
    expect(within(card(2)).getByText('v2 — status changed')).toBeInTheDocument()
    expect(card(2).querySelector('[data-history-source]')?.textContent).toBe('API')
    expect(within(card(2)).getByText('Activated by the pipeline')).toBeInTheDocument()
    expect(card(1).querySelector('[data-history-source]')?.textContent).toBe('AI')
    expect(within(card(1)).queryByText(/^by /)).toBeNull()
  })

  it('What changed: field before → after, steps by position, a masked parameter without its value', () => {
    renderPanel()
    expect(lines(card(3).querySelector('[data-history-changes]'))).toEqual([
      'Title: Login → Login works',
      'Step 1 action: Open /login → Open /sign-in',
      'Step 1 expected: Form → The form shows',
      'Step 2 added: Submit valid credentials',
      'Parameter token: masked value changed',
    ])
    const before = card(3).querySelector('[data-diff-before]') as HTMLElement
    expect(before.className).toContain('line-through')
    expect(before.className).toContain('bg-[var(--ui-danger-bg)]')
    expect((card(3).querySelector('[data-diff-after]') as HTMLElement).className).toContain('bg-[var(--ui-success-bg)]')
    expect(lines(card(2).querySelector('[data-history-changes]'))).toEqual(['Status: Draft → Active'])
  })

  it('the oldest card lists its changed fields only, and the executions recorded against it', () => {
    renderPanel()
    expect(card(1).querySelector('[data-history-changes]')).toBeNull()
    expect(within(card(1)).getByText('Changed: Title, Steps')).toBeInTheDocument()
    const runs = card(1).querySelector('[data-history-executions]') as HTMLElement
    expect(runs.textContent).toMatch(/^Ran in Release 4\.2 · passed · /)
    expect(card(3).querySelector('[data-history-executions]')).toBeNull()
  })

  it('two results of one plan item, each in its run, are both listed and name the run', () => {
    const ran = (runId: string, runName: string, execution_status: string) => ({
      plan_id: 'pl-1', plan_name: 'Release 4.2', item_id: 'it-1', execution_status, executed_at: '2026-10-11T09:00:00Z',
      plan_run_id: runId, plan_run_name: runName,
    })
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    renderPanel({ versions: [{ ...V1, executions: [ran('r-2', 'Run 2', 'passed'), ran('r-1', 'Run 1', 'failed')] }] })
    const listed = [...card(1).querySelectorAll('[data-history-executions] li')].map((li) => li.textContent)
    expect(listed[0]).toMatch(/^Ran in Release 4\.2, Run 2 · passed · /)
    expect(listed[1]).toMatch(/^Ran in Release 4\.2, Run 1 · failed · /)
    expect(errors).not.toHaveBeenCalled()
    errors.mockRestore()
  })

  it('Compare with current toggles a block under the card; the current version has none', () => {
    renderPanel()
    expect(within(card(3)).queryByRole('button', { name: 'Compare with current' })).toBeNull()
    const compare = within(card(1)).getByRole('button', { name: 'Compare with current' })
    fireEvent.click(compare)
    const block = card(1).querySelector('[data-history-compare]') as HTMLElement
    expect(block).toHaveTextContent('v1 → current (v3)')
    expect(lines(block)).toEqual([
      'Title: Login → Login works',
      'Status: Draft → Active',
      'Step 1 action: Open /login → Open /sign-in',
      'Step 1 expected: Form → The form shows',
      'Step 2 added: Submit valid credentials',
      'Parameter token: masked value changed',
    ])
    fireEvent.click(compare)
    expect(card(1).querySelector('[data-history-compare]')).toBeNull()
  })

  it('Compare says so when a version equals the current one', () => {
    const same = version(2, { title: 'Login works', steps: CASE.steps, parameters: [], status: 'active' })
    renderPanel({ versions: [version(3), same], caseItem: { ...CASE, parameters: [] } })
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Compare with current' }))
    expect(card(2).querySelector('[data-history-compare]')).toHaveTextContent('Same as the current version')
  })

  it('no masked value reaches the DOM', () => {
    const leaky = { ...CASE, steps: version(2).steps, parameters: [{ name: 'token', value: 's3cr3t-value', masked: true }] }
    renderPanel({
      caseItem: leaky,
      versions: [
        version(3, { parameters: [{ name: 'token', value: 'other-value', masked: true }] }),
        version(2, { parameters: [{ name: 'token', value: 'older-value', mode: 'hidden' }] }),
      ],
    })
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Compare with current' }))
    expect(lines(card(3).querySelector('[data-history-changes]'))).toEqual(['Parameter token: masked value changed'])
    expect(lines(card(2).querySelector('[data-history-compare]'))).toEqual(['Parameter token: masked value changed'])
    for (const value of ['s3cr3t-value', 'other-value', 'older-value']) expect(document.body.innerHTML).not.toContain(value)
  })

  it('Restore asks in the card; Cancel sends nothing; Restore sends the exact request and reports the new version', async () => {
    const restored = { ...CASE, version: 4, title: 'Login' }
    restoreVersion.mockResolvedValue(restored)
    const props = renderPanel()
    expect(within(card(3)).queryByRole('button', { name: 'Restore this version' })).toBeNull()
    fireEvent.click(within(card(1)).getByRole('button', { name: 'Restore this version' }))
    expect(restoreVersion).not.toHaveBeenCalled()
    const strip = card(1).querySelector('[data-inline-confirm]') as HTMLElement
    expect(strip.querySelector('p')?.textContent).toBe('Restore v1 as a new version? The status stays Active.')
    expect(document.querySelector('[role="dialog"], [aria-modal]')).toBeNull()

    fireEvent.click(within(strip).getByRole('button', { name: 'Cancel' }))
    expect(card(1).querySelector('[data-inline-confirm]')).toBeNull()
    expect(restoreVersion).not.toHaveBeenCalled()

    fireEvent.click(within(card(1)).getByRole('button', { name: 'Restore this version' }))
    fireEvent.click(within(card(1).querySelector('[data-inline-confirm]') as HTMLElement).getByRole('button', { name: 'Restore' }))
    await waitFor(() => expect(props.onRestored).toHaveBeenCalledWith(restored))
    expect(restoreVersion).toHaveBeenCalledTimes(1)
    expect(restoreVersion).toHaveBeenCalledWith('tc-1', { version: 1, expected_version: 3 })
    expect(toastSuccess).toHaveBeenCalledWith('Restored v1 as v4')
    expect(card(1).querySelector('[data-inline-confirm]')).toBeNull()
  })

  it('the same version back: nothing to restore, said in the card', async () => {
    restoreVersion.mockResolvedValue({ ...CASE })
    const props = renderPanel()
    fireEvent.click(within(card(2)).getByRole('button', { name: 'Restore this version' }))
    fireEvent.click(within(card(2).querySelector('[data-inline-confirm]') as HTMLElement).getByRole('button', { name: 'Restore' }))
    expect(await within(card(2)).findByText('v2 matches the current version: nothing to restore.')).toBeInTheDocument()
    expect(props.onRestored).not.toHaveBeenCalled()
    expect(toastSuccess).not.toHaveBeenCalled()
  })

  it('a 409: changed since you opened it, with Reload (onStale)', async () => {
    restoreVersion.mockRejectedValue({ response: { status: 409, data: { detail: { current_version: 5, expected_version: 3, message: 'stale' } } } })
    const props = renderPanel()
    fireEvent.click(within(card(1)).getByRole('button', { name: 'Restore this version' }))
    fireEvent.click(within(card(1).querySelector('[data-inline-confirm]') as HTMLElement).getByRole('button', { name: 'Restore' }))
    const notice = await within(card(1)).findByRole('alert')
    expect(notice).toHaveTextContent('This test case changed since you opened it.')
    expect(props.onRestored).not.toHaveBeenCalled()
    fireEvent.click(within(notice).getByRole('button', { name: 'Reload' }))
    expect(props.onStale).toHaveBeenCalledTimes(1)
    expect(within(card(1)).queryByRole('alert')).toBeNull()
  })

  it('another failure shows the server sentence, no Reload', async () => {
    restoreVersion.mockRejectedValue({ response: { status: 422, data: { detail: 'v1 cannot be restored: steps.0.action: blank' } } })
    renderPanel()
    fireEvent.click(within(card(1)).getByRole('button', { name: 'Restore this version' }))
    fireEvent.click(within(card(1).querySelector('[data-inline-confirm]') as HTMLElement).getByRole('button', { name: 'Restore' }))
    expect(await within(card(1)).findByText('v1 cannot be restored: steps.0.action: blank')).toBeInTheDocument()
    expect(within(card(1)).queryByRole('button', { name: 'Reload' })).toBeNull()
  })

  it('Export history offers the whole history of this case as a file (TM-2 E2), also to an account that cannot restore', () => {
    renderPanel({ canRestore: false })
    const button = screen.getByRole('button', { name: 'Export history' })
    expect(button).toHaveAttribute('data-data-export', 'case-history')
    expect(screen.queryAllByRole('menuitem')).toHaveLength(0)
    fireEvent.click(button)
    expect(screen.getAllByRole('menuitem').map((el) => el.querySelector('span')?.textContent)).toEqual(['CSV', 'Excel', 'JSON'])
    expect(screen.getByText('One row per saved version: what changed, who changed it and when.')).toBeInTheDocument()
  })

  it('no Export history while there is nothing to export', () => {
    render(<CaseHistoryPanel caseItem={CASE} versions={[]} isLoading={false} canRestore onRestored={vi.fn()} onStale={vi.fn()} />)
    expect(screen.queryByRole('button', { name: 'Export history' })).toBeNull()
  })

  it('no Restore when canRestore is false', () => {
    renderPanel({ canRestore: false })
    expect(screen.queryByRole('button', { name: 'Restore this version' })).toBeNull()
    expect(within(card(1)).getByRole('button', { name: 'Compare with current' })).toBeInTheDocument()
  })

  it('renders names, summaries and step text as text, never markup', () => {
    const evil = '<img src=x onerror=alert(1)>'
    renderPanel({ versions: [version(3, { changed_by_name: evil, change_summary: evil, steps: [STEP(1, evil)] }), version(2)] })
    expect(within(card(3)).getByText(`by ${evil}`)).toBeInTheDocument()
    expect(document.querySelector('[data-case-history] img')).toBeNull()
  })
})

describe('version labels (TM-3 V6)', () => {
  beforeEach(() => { labelVersion.mockReset() })
  const add = (n: number) => fireEvent.click(within(card(n)).getByRole('button', { name: `Add label to v${n}` }))
  const field = () => screen.getByRole('textbox')

  it('a labelled version shows its label and offers no other', () => {
    renderPanel({ canLabel: true, versions: [V3, { ...V2, label: 'release 2.4' }, V1] })
    expect(within(card(2)).getByText('release 2.4')).toBeInTheDocument()
    expect(within(card(2)).queryByRole('button', { name: /Add label/ })).toBeNull()
    expect(within(card(3)).getByRole('button', { name: 'Add label to v3' })).toBeInTheDocument()
  })

  it('someone who may not edit the case sees labels and no button', () => {
    renderPanel({ canLabel: false, versions: [V3, { ...V2, label: 'release 2.4' }, V1] })
    expect(screen.getByText('release 2.4')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Add label/ })).toBeNull()
  })

  it('says a label is set once, sends it trimmed, and asks for the history again', async () => {
    labelVersion.mockResolvedValue({ test_case_id: 'tc-1', version: 2, label: 'release 2.4' })
    const onLabelled = vi.fn()
    renderPanel({ canLabel: true, onLabelled })
    add(2)
    expect(screen.getByText('A label is set once and cannot be changed later.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save label' })).toBeDisabled()
    fireEvent.change(field(), { target: { value: '   ' } })
    expect(screen.getByRole('button', { name: 'Save label' })).toBeDisabled()
    fireEvent.change(field(), { target: { value: ' release 2.4 ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save label' }))
    await waitFor(() => expect(onLabelled).toHaveBeenCalledTimes(1))
    expect(labelVersion.mock.calls).toEqual([['tc-1', 2, 'release 2.4']])
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('a version someone else has named: their sentence, the text kept, and the history read again', async () => {
    labelVersion.mockRejectedValue({ response: { status: 409, data: { detail: 'v2 already has the label "release 2.3". A label is set once.' } } })
    const onLabelled = vi.fn()
    renderPanel({ canLabel: true, onLabelled })
    add(2)
    fireEvent.change(field(), { target: { value: 'release 2.4' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save label' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('v2 already has the label "release 2.3". A label is set once.')
    expect(field()).toHaveValue('release 2.4')
    expect(onLabelled).toHaveBeenCalledTimes(1)
  })

  it('once the list shows their label, the reason this one was not saved stays beside it', async () => {
    labelVersion.mockRejectedValue({ response: { status: 409, data: { detail: 'v2 already has the label "release 2.3". A label is set once.' } } })
    const props = { version: { version: 2, label: null }, caseId: 'tc-1', canLabel: true, onLabelled: vi.fn() }
    const { rerender } = render(<CaseVersionLabel {...props} />)
    fireEvent.click(screen.getByRole('button', { name: 'Add label to v2' }))
    fireEvent.change(field(), { target: { value: 'release 2.4' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save label' }))
    await screen.findByRole('alert')
    rerender(<CaseVersionLabel {...props} version={{ version: 2, label: 'release 2.3' }} />)
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.getByText('release 2.3')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('v2 already has the label "release 2.3".')
  })

  it('a save that failed is said in words and can be sent again', async () => {
    labelVersion.mockRejectedValue(new Error('500'))
    const onLabelled = vi.fn()
    renderPanel({ canLabel: true, onLabelled })
    add(1)
    fireEvent.change(field(), { target: { value: 'first' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save label' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The label could not be saved.')
    expect(screen.getByRole('button', { name: 'Save label' })).toBeEnabled()
    expect(onLabelled).not.toHaveBeenCalled()
  })
})

describe('requirement links and comparing any two versions', () => {
  const link = (key: string, link_type: string) => ({ requirement_key: key, requirement_key_norm: key, link_type })
  const A = version(1, { change_type: 'created', requirement_links: [link('PAY-1', 'verifies'), link('PAY-2', 'related')] })
  const B = version(2, { requirement_links: [link('PAY-1', 'partially_verifies'), link('PAY-3', 'verifies')], label: 'release 2.4' })
  const C = version(3, { title: 'Login works with SSO', requirement_links: [link('PAY-1', 'verifies'), link('PAY-2', 'related')], parameters: [{ name: 'token', value: null, masked: true }], changed_fields: ['parameters'] })
  const region = () => screen.getByRole('region', { name: 'Compare two versions' })
  const shown = () => lines(screen.queryByTestId('version-compare-changes'))
  const open = () => fireEvent.click(screen.getByRole('button', { name: 'Compare two versions' }))

  it('the card says which requirements were linked, unlinked, or linked in another way', () => {
    renderPanel({ versions: [A, B] })
    expect(lines(screen.getByTestId('history-changes-v2'))).toEqual([
      'Requirement PAY-1: verifies → partly verifies', 'Requirement PAY-2 unlinked', 'Requirement PAY-3 linked: verifies',
    ])
  })

  it('two versions need no comparison of their own', () => {
    renderPanel({ versions: [A, B] })
    expect(screen.queryByRole('button', { name: 'Compare two versions' })).toBeNull()
  })

  it('opens on the oldest against the newest; a version is named with its label', () => {
    renderPanel({ versions: [A, B, C] })
    open()
    expect(within(region()).getByLabelText('From')).toHaveValue('1')
    expect(within(region()).getByLabelText('To')).toHaveValue('3')
    expect(within(region()).getAllByRole('option', { name: 'v2 (release 2.4)' })).toHaveLength(2)
    expect(shown()).toEqual(['Title: Login works → Login works with SSO', 'Parameter token: masked value changed'])
  })

  it('any two can be chosen, swapped, and the same one twice is said', () => {
    renderPanel({ versions: [A, B, C] })
    open()
    fireEvent.change(within(region()).getByLabelText('To'), { target: { value: '2' } })
    expect(shown()).toEqual(['Requirement PAY-1: verifies → partly verifies', 'Requirement PAY-2 unlinked', 'Requirement PAY-3 linked: verifies'])
    fireEvent.click(within(region()).getByRole('button', { name: 'Swap' }))
    expect(within(region()).getByLabelText('From')).toHaveValue('2')
    expect(shown()).toEqual(['Requirement PAY-1: partly verifies → verifies', 'Requirement PAY-3 unlinked', 'Requirement PAY-2 linked: related'])
    fireEvent.change(within(region()).getByLabelText('To'), { target: { value: '2' } })
    expect(within(region()).getByText('Choose two different versions.')).toBeInTheDocument()
  })

  it('masked values that both versions hold are not called changed; the page says that they are not compared', () => {
    const token = [{ name: 'token', value: null, masked: true }]
    renderPanel({ versions: [version(1, { parameters: token }), version(2, { title: 'x', parameters: token }), version(3, { parameters: token, changed_fields: ['parameters'] })] })
    open()
    expect(within(region()).getByText('v1 and v3 read the same.')).toBeInTheDocument()
    expect(within(region()).getByText('Masked parameter values are not compared.')).toBeInTheDocument()
  })
})
