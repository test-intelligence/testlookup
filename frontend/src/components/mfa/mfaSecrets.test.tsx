/** The two one-time MFA screens: recovery codes and the enrolment key. Both must hand over the exact secret. */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { copyTextToClipboard } from '@/utils/clipboard'
import OtpAuthQr from './OtpAuthQr'
import RecoveryCodesPanel from './RecoveryCodesPanel'

vi.mock('@/utils/clipboard', () => ({ copyTextToClipboard: vi.fn() }))
const copy = vi.mocked(copyTextToClipboard)
const CODES = ['aaaa-1111', 'bbbb-2222']

beforeEach(() => {
  vi.resetAllMocks()
  copy.mockResolvedValue(true)
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  Reflect.deleteProperty(URL, 'createObjectURL')
  Reflect.deleteProperty(URL, 'revokeObjectURL')
})

describe('RecoveryCodesPanel', () => {
  it('cannot be left until the reader says the codes are saved', () => {
    const onAcknowledge = vi.fn()
    render(<RecoveryCodesPanel codes={CODES} onAcknowledge={onAcknowledge} acknowledgeLabel="Finish" />)
    const finish = screen.getByRole('button', { name: 'Finish' })
    fireEvent.click(finish)
    expect(onAcknowledge).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('checkbox'))
    fireEvent.click(finish)
    expect(onAcknowledge).toHaveBeenCalledTimes(1)
  })

  it('only a regenerated set warns that the old codes are dead', () => {
    const { rerender } = render(<RecoveryCodesPanel codes={CODES} onAcknowledge={vi.fn()} />)
    expect(screen.queryByText(/previous recovery codes have just been invalidated/)).toBeNull()
    rerender(<RecoveryCodesPanel codes={CODES} variant="regenerated" onAcknowledge={vi.fn()} />)
    expect(screen.getByText(/previous recovery codes have just been invalidated/)).toBeInTheDocument()
  })

  it('copies one code per line, and "Copied" reverts after two seconds', async () => {
    vi.useFakeTimers()
    render(<RecoveryCodesPanel codes={CODES} onAcknowledge={vi.fn()} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy all' })) })
    expect(screen.getByRole('button', { name: 'Copied' })).toBeInTheDocument()
    expect(copy).toHaveBeenCalledWith('aaaa-1111\nbbbb-2222')
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000) })
    expect(screen.getByRole('button', { name: 'Copy all' })).toBeInTheDocument()
  })

  it('a blocked clipboard never claims the codes were copied', async () => {
    copy.mockResolvedValue(false)
    render(<RecoveryCodesPanel codes={CODES} onAcknowledge={vi.fn()} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy all' })) })
    expect(copy).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Copy all' })).toBeInTheDocument()
  })

  it('downloads a text file that holds every code', async () => {
    let saved: Blob | undefined
    const revokeObjectURL = vi.fn()
    Object.assign(URL, { createObjectURL: (blob: Blob) => { saved = blob; return 'blob:codes' }, revokeObjectURL })
    let name = ''
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { name = this.download })
    render(<RecoveryCodesPanel codes={CODES} onAcknowledge={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Download .txt' }))
    expect(name).toBe('testlookup-recovery-codes.txt')
    const text = await new Promise<string>((resolve) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result))
      reader.readAsText(saved as Blob)
    })
    expect(text.split('\n')).toEqual(expect.arrayContaining(CODES))
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:codes')
  })
})

describe('OtpAuthQr', () => {
  const props = { otpauthUri: 'otpauth://totp/x', secret: 'ABCDEFGH', issuer: 'TestLookup', accountName: 'alice@example.com', digits: 6, periodSeconds: 30 }

  it('offers the key by hand beside the QR, with the settings an authenticator asks for', () => {
    render(<OtpAuthQr {...props} />)
    expect(screen.getByTitle(/enrollment QR code for alice@example.com/)).toBeInTheDocument()
    expect(screen.getByTestId('mfa-manual-secret').textContent?.replace(/\s/g, '')).toBe('ABCDEFGH')
    expect(screen.getByText('Time-based (6 digits)')).toBeInTheDocument()
    expect(screen.getByText('30s')).toBeInTheDocument()
  })

  it('copies the raw key, not the spaced display form', async () => {
    render(<OtpAuthQr {...props} />)
    fireEvent.click(screen.getByRole('button', { name: 'Copy setup key' }))
    expect(await screen.findByText('Copied')).toBeInTheDocument()
    expect(copy).toHaveBeenCalledWith('ABCDEFGH')
  })
  it('a blocked clipboard does not claim the key was copied', async () => {
    copy.mockResolvedValue(false)
    render(<OtpAuthQr {...props} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy setup key' })) })
    expect(copy).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('Copied')).toBeNull()
  })
})
