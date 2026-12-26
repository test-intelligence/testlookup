/**
 * TM-3 V3: the page and its Baselines section. More offers it only while the
 * project has baselines on; a link opens it either way (the section says that
 * they are off). The open baseline leaves the address with its project.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { SWRConfig } from 'swr'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useProjectStore } from '@/store/projectStore'
import TestManagementPage from './TestManagementPage'

const flags = vi.hoisted(() => ({ on: true }))
vi.mock('@/hooks/useFeatureFlags', () => ({
  useFeatureEnabled: (key: string) => key === 'test_baselines' && flags.on,
  useFeatureFlagStatus: () => flags.on,
}))
vi.mock('@/pages/test-management/BaselinesTab', () => ({
  default: ({ projectId }: { projectId: string }) => <p>baselines of {projectId}</p>,
}))

const [A, B] = ['project-1', 'project-2']
const OPEN = '9f000000-0000-4000-8000-000000000024'
const project = (id: string) => ({ activeProjectId: id, activeProject: { id, name: id, slug: id } as never })
const Address = () => <output data-testid="address">{useLocation().search}</output>

function show(path: string) {
  render(
    <SWRConfig value={{ provider: () => new Map() }}>
      <MemoryRouter initialEntries={[path]}><TestManagementPage /><Address /></MemoryRouter>
    </SWRConfig>,
  )
}

beforeEach(() => {
  flags.on = true
  useProjectStore.setState(project(A))
})

describe('More › Baselines', () => {
  it.each([[true, 1], [false, 0]])('with baselines on = %s the menu offers %i entry', async (on, entries) => {
    flags.on = on
    show('/test-management?tab=baselines')
    expect(await screen.findByText(`baselines of ${A}`)).toBeInTheDocument()
    fireEvent.click(screen.getByText(/^More/))
    expect(await screen.findByRole('menuitem', { name: 'Audit log' })).toBeInTheDocument()
    expect(screen.queryAllByRole('menuitem', { name: 'Baselines' })).toHaveLength(entries)
  })

  it('another project does not open the baseline of the one before', async () => {
    show(`/test-management?tab=baselines&baseline=${OPEN}`)
    await screen.findByText(`baselines of ${A}`)
    expect(screen.getByTestId('address')).toHaveTextContent(OPEN)
    act(() => { useProjectStore.setState(project(B)) })
    expect(await screen.findByText(`baselines of ${B}`)).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId('address').textContent).toBe('?tab=baselines'))
  })
})
