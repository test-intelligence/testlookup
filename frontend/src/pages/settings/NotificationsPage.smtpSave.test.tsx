/**
 * Saving and testing the mail server: exactly what is sent, the three meanings
 * of the password box (new, kept, removed), and what a refusal leaves on
 * screen. The mocked server keeps what the last save sent.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { appSettingsService } from '@/services/appSettingsService'
import { useAuthStore } from '@/store/authStore'
import { SmtpConfigCard } from './NotificationsPage'

vi.mock('@/services/appSettingsService', () => ({ appSettingsService: { getSmtpConfig: vi.fn(), updateSmtpConfig: vi.fn(), testSmtpConfig: vi.fn() } }))
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }))

const service = vi.mocked(appSettingsService)
const initialAuth = useAuthStore.getState()
const CONFIG = {
  enabled: true, host: 'smtp.example.com', port: 465, user: 'mailer', from_address: 'alerts@example.com', implicit_tls: true, password_set: true,
}
/** What Save sends for the form as it was read. */
const { password_set: _set, ...UNCHANGED } = { ...CONFIG, password: null as string | null }

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ user: { id: 'me', role: 'ADMIN' } as never })
  service.getSmtpConfig.mockResolvedValue(CONFIG)
  service.updateSmtpConfig.mockImplementation(async (sent) => ({ ...CONFIG, ...sent, password_set: sent.password == null ? true : sent.password !== '' }) as never)
})
afterEach(() => { useAuthStore.setState(initialAuth) })

const show = async () => { render(<SmtpConfigCard />); await screen.findByLabelText('SMTP Host') }
const type = (label: string | RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const password = () => screen.getByLabelText(/^Password/)
/** Save, and give back what was sent once the page is done with it. */
const save = async () => {
  const before = service.updateSmtpConfig.mock.calls.length
  click('Save')
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  await waitFor(() => expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled())
  expect(service.updateSmtpConfig).toHaveBeenCalledTimes(before + 1)
  return service.updateSmtpConfig.mock.calls[before][0]
}

describe('Save', () => {
  it('sends the whole form as it reads, and no user name as none', async () => {
    await show()
    type('SMTP Host', 'mail.example.org')
    type('Port', '587')
    type('From Address', 'qa@example.org')
    type(/^Username/, '')
    fireEvent.click(screen.getByRole('switch'))
    expect(await save()).toEqual({
      enabled: false, host: 'mail.example.org', port: 587, user: null, password: null, from_address: 'qa@example.org', implicit_tls: false,
    })
    expect(toast.success).toHaveBeenCalledWith('SMTP configuration saved')
  })

  it('sends the security mode chosen by hand, whatever the port suggests', async () => {
    await show()
    click('Use STARTTLS')
    expect(await save()).toEqual({ ...UNCHANGED, implicit_tls: false })
    click('Use implicit TLS')
    expect(await save()).toEqual({ ...UNCHANGED, implicit_tls: true })
  })

  it('a new password is sent once; after that the stored one is kept', async () => {
    await show()
    type(/^Password/, 'pass-one')
    expect((await save()).password).toBe('pass-one')
    expect(password()).toHaveValue('')
    expect(screen.getByTestId('smtp-password-status')).toHaveTextContent('Password saved.')
    expect((await save()).password).toBeNull()
  })

  it('Clear removes the stored password; Undo or a new one takes that back', async () => {
    await show()
    click('Clear')
    click('Undo')
    expect((await save()).password).toBeNull()
    click('Clear')
    type(/^Password/, 'typed and')
    type(/^Password/, '')
    expect((await save()).password).toBeNull()
    click('Clear')
    type(/^Password/, 'pass-two')
    expect((await save()).password).toBe('pass-two')
    click('Clear')
    expect((await save()).password).toBe('')
    expect(screen.queryByTestId('smtp-password-status')).not.toBeInTheDocument()
    expect(password()).toHaveAttribute('placeholder', 'Enter password')
    expect((await save()).password).toBeNull()
  })

  it('a refused one says so and keeps everything typed for another try', async () => {
    service.updateSmtpConfig.mockRejectedValueOnce(new Error('no'))
    await show()
    type('SMTP Host', 'mail.example.org')
    type(/^Password/, 'pass-one')
    await save()
    expect(toast.error).toHaveBeenCalledWith('Failed to save SMTP configuration')
    expect(screen.getByLabelText('SMTP Host')).toHaveValue('mail.example.org')
    expect(await save()).toEqual({ ...UNCHANGED, host: 'mail.example.org', password: 'pass-one' })
  })
})

describe('Send test email', () => {
  it.each([
    ['was sent', () => service.testSmtpConfig.mockResolvedValue({ success: true, message: 'Test email sent to me' }), 'success', 'Test email sent to me'],
    ['was refused by the mail server', () => service.testSmtpConfig.mockResolvedValue({ success: false, message: 'Wrong password' }), 'error', 'Wrong password'],
    ['could not be asked for', () => service.testSmtpConfig.mockRejectedValue(new Error('no')), 'error', 'Test connection failed'],
  ] as const)('says when it %s, and can be pressed again', async (_what, answer, kind, message) => {
    answer()
    await show()
    click('Send test email')
    expect(screen.getByRole('button', { name: 'Send test email' })).toBeDisabled()
    await waitFor(() => expect(toast[kind]).toHaveBeenCalledWith(message))
    expect(toast[kind === 'success' ? 'error' : 'success']).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Send test email' })).toBeEnabled()
  })

  it('is not offered while delivery is off', async () => {
    service.getSmtpConfig.mockResolvedValue({ ...CONFIG, enabled: false })
    await show()
    expect(screen.getByText('Disabled')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send test email' })).toBeDisabled()
  })
})
