/** Leaving the page of one run when another project is selected: with the real store and router. */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { MemoryRouter, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import type { Project } from '@/types/projects'
import { useProjectChangeRedirect } from './useProjectChange'

const project = (id: string) => ({ id, name: id }) as Project
const OWN: Record<string, string> = { a: 'p-1', b: 'p-2' }
const select = (id: string | null) => act(() => useProjectStore.getState().setActiveProject(id === null ? null : project(id)))

function RunPage() {
  const { id = '' } = useParams()
  useProjectChangeRedirect('/runs', id !== 'draft', OWN[id])
  return null
}

/** As the search box in the top bar does: select the result's project, then open its page. */
function SearchResult() {
  const navigate = useNavigate()
  return (
    <button type="button" onClick={() => {
      useProjectStore.getState().setActiveProject(project('p-2'))
      navigate('/runs/b')
    }}>
      Open run b
    </button>
  )
}

const Where = () => <output>{useLocation().pathname}</output>
const path = () => screen.getByRole('status').textContent

function openPage(entry = '/runs/a') {
  render(
    <MemoryRouter initialEntries={[entry]}>
      <SearchResult />
      <Where />
      <Routes>
        <Route path="/runs/:id" element={<RunPage />} />
        <Route path="/runs" element={null} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  useProjectStore.setState({ activeProjectId: ALL_PROJECTS_ID, activeProject: null })
})

describe('useProjectChangeRedirect', () => {
  it('opens the search result of another project, not the list', async () => {
    openPage()
    fireEvent.click(screen.getByRole('button', { name: 'Open run b' }))
    await act(async () => {})
    expect(path()).toBe('/runs/b')
  })

  it.each([
    { selected: 'p-2', ends: '/runs', why: 'another project was selected' },
    { selected: 'p-1', ends: '/runs/a', why: 'the project of the open run was selected' },
  ])('ends at $ends when $why', ({ selected, ends }) => {
    openPage()
    expect(path()).toBe('/runs/a')
    select(selected)
    expect(path()).toBe(ends)
  })

  it('leaves for the list when all projects are selected', () => {
    select('p-1')
    openPage()
    select(null)
    expect(path()).toBe('/runs')
  })

  it('stays on a page it is switched off for', () => {
    openPage('/runs/draft')
    select('p-2')
    expect(path()).toBe('/runs/draft')
  })

  it('stays when only the name of the selected project was read again', () => {
    select('p-1')
    openPage('/runs/b')
    act(() => useProjectStore.setState({ activeProject: { ...project('p-1'), name: 'Renamed' } }))
    expect(path()).toBe('/runs/b')
  })
})
