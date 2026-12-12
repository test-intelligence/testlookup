import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import EmailReportContentCard from './EmailReportContentCard'
import { emailReportContent, type PersonalReportContent } from '@/services/emailReportContent'
import { useAuthStore, type User } from '@/store/authStore'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'

const defaults: PersonalReportContent = {
  available_sections: ['project', 'results'], selected_sections: ['project', 'results'],
  roles: ['VIEWER'], using_defaults: true, can_manage_roles: false,
}

function openCard() {
  render(<MemoryRouter><SWRConfig value={{ provider: () => new Map() }}><EmailReportContentCard /></SWRConfig></MemoryRouter>)
  fireEvent.click(screen.getByRole('button', { name: 'My email report sections' }))
}

beforeEach(() => {
  useAuthStore.setState({ user: { id: 'reader' } as User })
  useProjectStore.setState({ activeProjectId: 'first' })
})
afterEach(() => vi.restoreAllMocks())

describe('personal email report settings', () => {
  it('waits for a specific project and never offers a form after a failed read', async () => {
    const read = vi.spyOn(emailReportContent, 'personal').mockRejectedValue(new Error('unavailable'))
    useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID })
    openCard()
    expect(screen.getByText(/Select a project/)).toBeVisible()
    expect(read).not.toHaveBeenCalled()
    act(() => useProjectStore.setState({ activeProjectId: 'first' }))
    await screen.findByRole('alert')
    expect(screen.queryByRole('button', { name: 'Save sections' })).toBeNull()
  })

  it('saves an explicit empty selection and preserves it on a failed save', async () => {
    vi.spyOn(emailReportContent, 'personal').mockResolvedValue(defaults)
    const save = vi.spyOn(emailReportContent, 'savePersonal')
      .mockRejectedValueOnce({ response: { data: { detail: 'Policy changed' } } })
      .mockResolvedValue({ ...defaults, selected_sections: [], using_defaults: false })
    openCard()
    fireEvent.click(await screen.findByLabelText('Project details'))
    fireEvent.click(screen.getByLabelText('Test result totals'))
    const saveButton = screen.getByRole('button', { name: 'Save sections' })
    fireEvent.click(saveButton)
    expect(await screen.findByRole('alert')).toHaveTextContent('Policy changed')
    expect(screen.getByText(/only a delivery notice/)).toBeVisible()
    fireEvent.click(saveButton)
    await screen.findByText(/Using your selection/)
    expect(save).toHaveBeenLastCalledWith('first', [])
    expect(saveButton).toBeDisabled()
  })

  it('drops unsaved edits when switching projects', async () => {
    vi.spyOn(emailReportContent, 'personal').mockResolvedValue(defaults)
    openCard()
    fireEvent.click(await screen.findByLabelText('Project details'))
    expect(screen.getByLabelText('Project details')).not.toBeChecked()
    act(() => useProjectStore.setState({ activeProjectId: 'second' }))
    await waitFor(() => expect(screen.getByLabelText('Project details')).toBeChecked())
    expect(screen.getByRole('button', { name: 'Save sections' })).toBeDisabled()
  })
})
