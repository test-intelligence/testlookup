import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import OnboardingPage from './OnboardingPage'

const state = vi.hoisted(() => ({ canViewSettings: false, status: 'pending' }))
vi.mock('@/hooks/usePermissions', () => ({ usePermissions: () => ({
  canViewSettings: state.canViewSettings, isQaLead: state.canViewSettings,
  // The Upload from the CLI panel asks for a role; a person who can see settings here is a QA lead.
  hasRole: () => state.canViewSettings,
}) }))
// The Upload from the CLI panel reads which CLI download this server offers; none in this test.
vi.mock('@/hooks/useCliWheel', () => ({ useCliWheel: () => ({ data: { available: false }, isLoading: false, error: undefined }) }))
vi.mock('@/store/projectStore', () => ({
  ALL_PROJECTS_ID: '__ALL__',
  useProjectStore: (selector: (s: { activeProjectId: string }) => unknown) => selector({ activeProjectId: 'project-one' }),
}))
vi.mock('@/hooks/useOnboardingStatus', () => ({ useOnboardingStatus: () => ({
  isLoading: false, mutate: vi.fn(), status: {
    progress_pct: 0, total_count: 1, is_complete: false,
    steps: [{ key: 'connect_jira', label: 'Connect Jira', description: 'Link issues', status: state.status }],
  },
}) }))

const renderPage = () => render(<MemoryRouter initialEntries={['/getting-started']}><Routes>
  <Route path="/getting-started" element={<OnboardingPage />} />
  <Route path="/settings/integrations" element={<p>Integration settings</p>} />
</Routes></MemoryRouter>)

describe('TL-18 role-aware integration setup', () => {
  it.each(['pending', 'completed'])('gives a role handoff for read-only users when %s', status => {
    state.status = status
    state.canViewSettings = false
    renderPage()
    expect(screen.getByText(/A QA Lead or Administrator must configure this integration/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Set Up' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^View/ })).not.toBeInTheDocument()
  })
  it('preserves the working setup destination for permitted users', () => {
    state.status = 'pending'
    state.canViewSettings = true
    renderPage()
    fireEvent.click(screen.getByRole('button', { name: 'Set Up' }))
    expect(screen.getByText('Integration settings')).toBeInTheDocument()
  })
})
