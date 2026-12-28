/**
 * TM-4 A5: the electronic signature part of a decision's form, and the list
 * of the signatures on an item. The screens that use them are tested in
 * pages/test-management/signedDecisions.test.tsx.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const factor = vi.hoisted(() => ({ asked: [] as boolean[], data: { enabled: true } as { enabled: boolean } | undefined }))
vi.mock('@/hooks/useMfaStatus', () => ({
  useMfaStatus: (enabled: boolean) => { factor.asked.push(enabled); return { data: enabled ? factor.data : undefined } },
}))
vi.mock('@/services/testManagementService', () => ({ testManagementService: { listSignatures: vi.fn() } }))

import { testManagementService } from '@/services/testManagementService'
import { asksForSignature, learnsSignatureRule } from '@/services/signatureRule'
import { useAuthStore } from '@/store/authStore'
import { useProjectStore } from '@/store/projectStore'
import type { TestSignature } from '@/types/test-management'
import SignatureList from './SignatureList'
import TransitionReasonDialog from './TransitionReasonDialog'
import { SIGNATURE_CHANGED, signOf } from './signatureModel'

const list = vi.mocked(testManagementService.listSignatures)
const onConfirm = vi.fn()
const project = (required?: boolean) => ({ id: 'p-1', name: 'Shop', require_electronic_signatures: required })

function open(action: 'approve' | 'reject' | 'request_changes' = 'approve') {
  return render(
    <TransitionReasonDialog
      title="Approve" description="d" confirmLabel="Send" fieldLabel="Notes" sign={signOf('p-1', action)}
      onCancel={() => undefined} onConfirm={onConfirm}
    />,
  )
}
const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement
const type = (name: string, value: string) => fireEvent.change(field(name), { target: { value } })
const notes = (value = 'Read it') => fireEvent.change(screen.getByRole('textbox', { name: /Notes/ }), { target: { value } })
const send = () => screen.getByRole('button', { name: 'Send' })

beforeEach(() => {
  vi.resetAllMocks()
  factor.asked = []
  factor.data = { enabled: true }
  act(() => {
    useProjectStore.setState({ projects: [project(true)] as never })
    useAuthStore.setState({ user: { id: 'u', username: 'ada', full_name: 'Ada Lovelace', role: 'QA_LEAD' } as never })
  })
})
afterEach(() => act(() => {
  useProjectStore.setState({ projects: [] })
  useAuthStore.setState({ user: null })
}))

describe('the signature in a decision form', () => {
  it('needs the notes, a meaning and the password, and sends all three', async () => {
    open()
    expect(screen.getByRole('group', { name: 'Electronic signature' })).toHaveTextContent('You are signing as Ada Lovelace.')
    notes()
    expect(send()).toBeDisabled()
    type('Password', ' secret ')
    expect(send()).toBeDisabled()
    type('Meaning', 'approved')
    expect(send()).toBeEnabled()
    fireEvent.click(send())
    // A password is sent as it was typed.
    await waitFor(() => expect(onConfirm.mock.calls).toEqual([['Read it', { meaning: 'approved', method: 'password', proof: ' secret ' }]]))
  })

  it('after an attempt the password is typed again; the notes and the meaning stay', async () => {
    open()
    notes()
    type('Meaning', 'verified')
    type('Password', 'wrong')
    fireEvent.keyDown(field('Password'), { key: 'Enter' })
    await waitFor(() => expect(field('Password')).toHaveValue(''))
    expect(onConfirm).toHaveBeenCalledTimes(1)
    expect(field('Meaning')).toHaveValue('verified')
    expect(screen.getByRole('textbox', { name: /Notes/ })).toHaveValue('Read it')
    // Enter with something missing sends nothing.
    fireEvent.keyDown(field('Password'), { key: 'Enter' })
    expect(onConfirm).toHaveBeenCalledTimes(1)
  })

  it('an authenticator code is sent without its spaces, and a typed password is not kept for it', async () => {
    open()
    notes()
    type('Meaning', 'reviewed')
    type('Password', 'secret')
    expect(field('Password').type).toBe('password')
    type('Sign with', 'totp')
    expect(field('Authenticator code')).toHaveValue('')
    type('Authenticator code', '123 456')
    fireEvent.click(send())
    await waitFor(() => expect(onConfirm.mock.calls[0][1]).toEqual({ meaning: 'reviewed', method: 'totp', proof: '123456' }))
  })

  it('an account without an authenticator is offered the password only', () => {
    factor.data = { enabled: false }
    open()
    expect(screen.queryByLabelText('Sign with')).not.toBeInTheDocument()
    expect(field('Password')).toBeInTheDocument()
  })

  it('a password that was typed before the setting was switched off is not sent', async () => {
    open()
    notes()
    type('Meaning', 'approved')
    type('Password', 'secret')
    act(() => useProjectStore.setState({ projects: [project(false)] as never }))
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
    fireEvent.click(send())
    await waitFor(() => expect(onConfirm.mock.calls).toEqual([['Read it']]))
  })

  it('a rejection cannot be signed as approved', () => {
    open('reject')
    expect([...field('Meaning').querySelectorAll('option')].map((o) => o.textContent)).toEqual(['Choose', 'Reviewed', 'Verified'])
  })

  it.each([
    ['the setting is off', false, 'approve'],
    ['an older server sends no setting', undefined, 'approve'],
    ['the change is not a signed one', true, 'request_changes'],
  ] as const)('asks for nothing, and reads nothing about the account, when %s', (_why, required, action) => {
    act(() => useProjectStore.setState({ projects: [project(required)] as never }))
    open(action)
    notes()
    expect(screen.queryByRole('group', { name: 'Electronic signature' })).not.toBeInTheDocument()
    expect(factor.asked).not.toContain(true)
    fireEvent.click(send())
    expect(onConfirm.mock.calls).toEqual([['Read it']])
  })
})

describe('a setting switched on while the page is open', () => {
  const refusal = (detail: unknown) => ({ response: { status: 403, data: { detail } } })

  it('the refusal makes the open form ask for the signature', async () => {
    act(() => useProjectStore.setState({
      projects: [project(false)] as never,
      refreshProjects: async () => { useProjectStore.setState({ projects: [project(true)] as never }); return [] },
    }))
    open()
    expect(screen.queryByLabelText('Meaning')).not.toBeInTheDocument()
    const refused = refusal({ code: 'signature_required', message: 'This project requires …' })
    await act(async () => { await expect(learnsSignatureRule(Promise.reject(refused))).rejects.toBe(refused) })
    expect(field('Meaning')).toBeInTheDocument()
  })

  it('no other refusal reads the projects again, and an answer passes through', async () => {
    const refreshProjects = vi.fn()
    act(() => useProjectStore.setState({ refreshProjects }))
    for (const detail of ['Not allowed', { code: 'other' }, [{ msg: 'x' }], undefined]) {
      expect(asksForSignature(refusal(detail))).toBe(false)
      await expect(learnsSignatureRule(Promise.reject(refusal(detail)))).rejects.toBeTruthy()
    }
    await expect(learnsSignatureRule(Promise.resolve(7))).resolves.toBe(7)
    expect(refreshProjects).not.toHaveBeenCalled()
  })
})

describe('the signatures on an item', () => {
  const row = (over: Partial<TestSignature> = {}): TestSignature => ({
    id: 's-1', entity_type: 'test_case', entity_id: 'c-1', entity_label: 'Pay by card', entity_version: 4, action: 'approve', meaning: 'reviewed',
    method: 'totp', content_digest: 'ab'.repeat(32), signer_id: 'u', signer_name: 'Ada Lovelace', signed_at: '2026-12-27T10:00:00Z', content_matches: true, ...over,
  })
  const show = (revision: string | number = 4) => (
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}><SignatureList kind="cases" id="c-1" revision={revision} /></SWRConfig>
  )

  it('says who, what it means, which decision, when and how, and what no longer matches', async () => {
    list.mockResolvedValue([
      row({ content_matches: false }), row({ id: 's-2', action: 'close', entity_version: null, method: 'password', content_matches: null }), row({ id: 's-3' }),
    ])
    render(show())
    const [changed, reopened, same] = await screen.findAllByRole('listitem')
    expect(changed).toHaveTextContent(/^Reviewed by Ada Lovelace · Approval of version 4 · Dec 27.* · Authenticator code · /)
    expect(changed).toHaveTextContent(SIGNATURE_CHANGED)
    expect(reopened).toHaveTextContent(/· Close · Dec 27.* · Password · The run was reopened after this signature\.$/)
    expect(same).toHaveTextContent(/Authenticator code$/)
    expect(list).toHaveBeenCalledWith('cases', 'c-1')
  })

  it('shows nothing for an item nobody signed', async () => {
    list.mockResolvedValue([])
    const { container } = render(show())
    await waitFor(() => expect(list).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })

  it('says when they could not be read, and reads them again', async () => {
    list.mockRejectedValueOnce(new Error('x')).mockResolvedValue([row()])
    render(show())
    expect(await screen.findByRole('status')).toHaveTextContent('The signatures could not be read.')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('listitem')).toHaveTextContent('Ada Lovelace')
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})
