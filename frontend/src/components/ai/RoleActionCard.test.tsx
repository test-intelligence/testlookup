/** The recommended actions per role: which are shown, and what the copy button says it did. */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import toast from 'react-hot-toast'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { copyTextToClipboard } from '@/utils/clipboard'
import RoleActionCard from './RoleActionCard'

vi.mock('@/utils/clipboard', () => ({ copyTextToClipboard: vi.fn() }))
vi.mock('react-hot-toast', () => ({ default: { error: vi.fn(), success: vi.fn() } }))

const ACTIONS = { qa: 'Rerun the suite', sre: 'Restart the node', somebody: 'Not a role' }
const ticks = () => document.querySelectorAll('.lucide-check')

beforeEach(() => vi.clearAllMocks())

describe('copying an action', () => {
  it('copies its text and ticks that one', async () => {
    vi.mocked(copyTextToClipboard).mockResolvedValue(true)
    render(<RoleActionCard roleActions={ACTIONS} />)
    fireEvent.click(screen.getAllByTitle('Copy to clipboard')[1])
    await waitFor(() => expect(ticks()).toHaveLength(1))
    expect(copyTextToClipboard).toHaveBeenCalledWith('Restart the node')
    expect(screen.getAllByTitle('Copy to clipboard')[1].querySelector('.lucide-check')).not.toBeNull()
    expect(toast.error).not.toHaveBeenCalled()
  })

  it('that the browser refused is said, not ticked', async () => {
    vi.mocked(copyTextToClipboard).mockResolvedValue(false)
    render(<RoleActionCard roleActions={ACTIONS} />)
    fireEvent.click(screen.getAllByTitle('Copy to clipboard')[0])
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Clipboard access denied — copy manually'))
    expect(ticks()).toHaveLength(0)
  })
})

describe('the roles', () => {
  it('shows the known ones; a chip hides and shows its role, and the last one stays', () => {
    render(<RoleActionCard roleActions={ACTIONS} />)
    expect(screen.queryByText('Not a role')).toBeNull()
    const chip = (name: string) => screen.getByRole('button', { name })
    fireEvent.click(chip('QA'))
    expect(screen.queryByText('Rerun the suite')).toBeNull()
    // The last one: with it the chips would go too, and nothing could bring a role back.
    fireEvent.click(chip('SRE'))
    expect(screen.getByText('Restart the node')).toBeInTheDocument()
    fireEvent.click(chip('QA'))
    expect(screen.getByText('Rerun the suite')).toBeInTheDocument()
    expect(screen.getByText('Restart the node')).toBeInTheDocument()
  })

  it('a role hidden for one failure hides nothing where it is the only one', () => {
    const { rerender } = render(<RoleActionCard roleActions={ACTIONS} />)
    fireEvent.click(screen.getByRole('button', { name: 'QA' }))
    rerender(<RoleActionCard roleActions={{ qa: 'Quarantine it' }} />)
    expect(screen.getByText('Quarantine it')).toBeInTheDocument()
  })

  it('a given role is the only one, without chips; none at all shows nothing', () => {
    const { container, rerender } = render(<RoleActionCard roleActions={ACTIONS} filterRoles={['sre']} compact />)
    expect(screen.queryByText('Rerun the suite')).toBeNull()
    expect(screen.queryByRole('button', { name: 'SRE' })).toBeNull()
    rerender(<RoleActionCard roleActions={{}} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('the copy button (issue 1000)', () => {
  it('is always shown, one per role, named for its role', () => {
    render(<RoleActionCard roleActions={ACTIONS} />)
    const copy = [screen.getByRole('button', { name: 'Copy the QA action' }), screen.getByRole('button', { name: 'Copy the SRE action' })]
    for (const button of copy) {
      // It was `opacity-0 group-hover:opacity-100`: drawn only while the pointer was over the card.
      expect(button.className).not.toMatch(/opacity-0|group-hover/)
      expect(button.closest('.group')).toBeNull()
    }
  })
})
