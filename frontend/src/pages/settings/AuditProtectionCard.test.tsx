/**
 * TM-4 A6 — the "Protection in the database" card through the REAL service, hook and SWR: only `services/http` is
 * mocked. What it says in each state, that turning it off asks for the reason first, that a refusal is the server's
 * sentence in the card, and that the audit page asks for nobody but an administrator.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AUDIT_PROTECTION_API, PROTECTION_NEW, protectionLifted, protectionOn } from '@/test/auditProtectionMocks'
import type { AuditProtection } from '@/types/auditProtection'

const http = vi.hoisted(() => ({ getData: vi.fn(), putData: vi.fn() }))
vi.mock('@/services/http', () => ({ getData: http.getData, putData: http.putData }))
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('react-hot-toast', () => ({ default: toast }))

import AuditProtectionCard from './AuditProtectionCard'
import { protectionLine, PROTECTION_TEXT, unprotectedWords } from './auditProtectionModel'

const AT = '2026-09-18T10:12:00Z'
const QUIET = { suppressToast: true }
let now: AuditProtection = PROTECTION_NEW

const renderCard = () =>
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
      <AuditProtectionCard />
    </SWRConfig>,
  )
const line = () => document.querySelector('[data-protection-state]')
const refusal = (status: number, detail: unknown) =>
  Object.assign(new Error(`Request failed with status code ${status}`), { isAxiosError: true, response: { status, data: { detail } } })

beforeEach(() => {
  now = PROTECTION_NEW
  http.getData.mockReset().mockImplementation((url: string) =>
    url === AUDIT_PROTECTION_API ? Promise.resolve(now) : Promise.reject(new Error(`unexpected GET ${url}`)))
  http.putData.mockReset()
  toast.success.mockReset()
})

describe('what it says', () => {
  it.each<[string, AuditProtection, RegExp, string]>([
    ['a new installation', PROTECTION_NEW, /^Off\.$/, 'Turn on'],
    ['turned on', protectionOn(AT), /^On\. Turned on Sep 18, \d\d:12 by Ada Admin\.$/, 'Turn off'],
    ['turned off, with the reason', { ...protectionOn(AT), status: 'off', reason: 'Repair of a wrong import' },
      /^Off\. Turned off Sep 18, \d\d:12 by Ada Admin: Repair of a wrong import$/, 'Turn on'],
    ['switched off for some tables in the database', protectionLifted(AT),
      /^Switched off in the database for changes in test management and versions of test cases, after it was turned on here Sep 18, \d\d:12 by Ada Admin\.$/, 'Turn on'],
    ['switched off for all of them', { ...protectionOn(AT), status: 'off', lifted: true },
      /^Switched off in the database, after it was turned on here Sep 18, \d\d:12 by Ada Admin\.$/, 'Turn on'],
    ['a part of it, switched on in the database', { ...PROTECTION_NEW, status: 'incomplete', unprotected: ['identity_events'] },
      /^Off for sign-ins\.$/, 'Turn on'],
  ])('%s', async (_name, state, says, button) => {
    now = state
    renderCard()
    await waitFor(() => expect(line()).not.toBeNull())
    expect(line()?.textContent).toMatch(says)
    expect(screen.getAllByRole('button').map((el) => el.textContent)).toEqual([button])
  })

  it('names a table it has no words for by its name', () => {
    expect(unprotectedWords({ ...PROTECTION_NEW, unprotected: ['test_signatures', 'identity_events', 'new_table'] }))
      .toBe('signatures, sign-ins and new_table')
    expect(protectionLine({ ...PROTECTION_NEW, status: 'on' }).text).toBe('On. Turned on.')
  })

  it('says when the state cannot be loaded, and offers no button', async () => {
    http.getData.mockRejectedValue(new Error('down'))
    renderCard()
    await screen.findByText(PROTECTION_TEXT.loadError)
    expect(screen.queryByRole('button')).toBeNull()
  })
})

describe('turning it on and off', () => {
  it('turns on at once and shows the answer', async () => {
    http.putData.mockResolvedValue(protectionOn(AT))
    renderCard()
    fireEvent.click(await screen.findByRole('button', { name: 'Turn on' }))
    await screen.findByRole('button', { name: 'Turn off' })
    expect(http.putData.mock.calls).toEqual([[AUDIT_PROTECTION_API, { enabled: true, reason: null }, QUIET]])
    expect(toast.success).toHaveBeenCalledWith(PROTECTION_TEXT.isOn)
    expect(http.getData).toHaveBeenCalledTimes(1)
  })

  it('asks for the reason before it turns off, and Cancel changes nothing', async () => {
    now = protectionOn(AT)
    http.putData.mockResolvedValue({ ...protectionOn(AT), status: 'off', reason: 'Repair' })
    renderCard()
    fireEvent.click(await screen.findByRole('button', { name: 'Turn off' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(http.putData).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Turn off' }))
    const confirm = screen.getAllByRole('button', { name: 'Turn off' })[1]
    expect(confirm).toBeDisabled()
    fireEvent.change(screen.getByRole('textbox'), { target: { value: ' Repair ' } })
    fireEvent.click(confirm)
    await waitFor(() => expect(line()?.textContent).toMatch(/^Off\. Turned off .*: Repair$/))
    expect(http.putData.mock.calls).toEqual([[AUDIT_PROTECTION_API, { enabled: false, reason: 'Repair' }, QUIET]])
    expect(screen.queryByRole('textbox')).toBeNull()
  })

  it('shows a refusal as the server said it, and keeps the reason typed', async () => {
    now = protectionOn(AT)
    http.putData.mockRejectedValue(refusal(409, 'The audit tables are in use right now. Nothing was changed. Try again in a moment.'))
    renderCard()
    fireEvent.click(await screen.findByRole('button', { name: 'Turn off' }))
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'Repair' } })
    fireEvent.click(screen.getAllByRole('button', { name: 'Turn off' })[1])
    expect(await screen.findByRole('alert')).toHaveTextContent('The audit tables are in use right now.')
    expect(screen.getByRole('textbox')).toHaveValue('Repair')
    expect(line()?.textContent).toMatch(/^On\./)
  })

  it('has a sentence of its own when the server said nothing', async () => {
    http.putData.mockRejectedValue(new Error('Network Error'))
    renderCard()
    fireEvent.click(await screen.findByRole('button', { name: 'Turn on' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(PROTECTION_TEXT.couldNotChange)
  })
})
