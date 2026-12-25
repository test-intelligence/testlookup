/** Choosing and syncing the knowledge sources a generation reads. */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { KnowledgeSource } from '@/types/rag-generation'
import KnowledgeSourcePicker from './KnowledgeSourcePicker'

const source = (id: string, over: Partial<KnowledgeSource> = {}) =>
  ({ id, title: `Doc ${id}`, source_type: 'jira_issue', sync_status: 'synced', is_archived: false, ...over }) as KnowledgeSource

const show = (sources: KnowledgeSource[], over: object = {}) => {
  const onToggle = vi.fn()
  const onSync = vi.fn()
  render(<KnowledgeSourcePicker sources={sources} selectedIds={['a']} onToggle={onToggle} onSync={onSync} {...over} />)
  return { onToggle, onSync }
}

describe('KnowledgeSourcePicker', () => {
  it('loading does not claim there are no sources', () => {
    show([], { loading: true })
    expect(screen.getByText('Loading knowledge sources...')).toBeInTheDocument()
    expect(screen.queryByText(/No knowledge sources registered/)).toBeNull()
  })

  it('no sources says how they are added', () => {
    show([])
    expect(screen.getByText(/No knowledge sources registered.*QA engineer adds them/)).toBeInTheDocument()
  })

  it('hides archived sources, marks the chosen one, and toggles the one clicked', () => {
    const { onToggle, onSync } = show([source('a'), source('b'), source('old', { is_archived: true })])
    expect(screen.queryByText('Doc old')).toBeNull()
    expect(screen.getByRole('button', { name: /Doc a/ })).toHaveAttribute('aria-pressed', 'true')
    const b = screen.getByRole('button', { name: /Doc b/ })
    expect(b).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(b)
    expect(onToggle).toHaveBeenCalledWith('b')
    expect(onSync).not.toHaveBeenCalled()
  })

  it('a source already syncing cannot be synced again', () => {
    const { onSync, onToggle } = show([source('a', { sync_status: 'syncing' }), source('b', { sync_status: 'failed' })])
    const buttons = screen.getAllByTitle('Sync source')
    expect(buttons).toHaveLength(1)
    fireEvent.click(buttons[0])
    expect(onSync).toHaveBeenCalledWith('b')
    expect(onToggle).not.toHaveBeenCalled()
  })

  it('disabled: neither choosing nor syncing does anything', () => {
    const { onToggle, onSync } = show([source('b')], { disabled: true })
    fireEvent.click(screen.getByRole('button', { name: /Doc b/ }))
    fireEvent.click(screen.getByTitle('Sync source'))
    expect(onToggle).not.toHaveBeenCalled()
    expect(onSync).not.toHaveBeenCalled()
  })
})
