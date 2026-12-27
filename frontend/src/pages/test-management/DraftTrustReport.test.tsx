import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { TrustGroup } from '@/services/pullRequests'
import DraftTrustReport from './DraftTrustReport'

const small = { count: 1, total: 2, samples: 2, minimum: 10, percent: null }
const agent: TrustGroup = {
  authorship: 'agent', accepted: small, caught_faults: { ...small, count: 12, total: 15 },
  confirmed: small, removed: small, rejected_later: small, post_merge: small, linked_defects: 2,
}

describe('DraftTrustReport', () => {
  it('shows raw counts but never calculates a percentage from sparse samples', () => {
    render(<DraftTrustReport groups={[agent]} />)
    screen.getByText('Trust report by PR author').click()
    const table = screen.getByRole('table')
    expect(table).toHaveTextContent('12 of 15')
    expect(table).toHaveTextContent('Too few samples · n = 2')
    expect(table).not.toHaveTextContent('%')
    expect(table).toHaveTextContent('Defects 2')
  })

  it('retains a measured zero and the unknown group without any policy controls', () => {
    const person: TrustGroup = { ...agent, authorship: 'person',
      accepted: { ...small, count: 0, total: 12, samples: 12, percent: 0 } }
    render(<DraftTrustReport groups={[agent, person, { ...agent, authorship: 'unknown' }]} />)
    screen.getByText('Trust report by PR author').click()
    const row = screen.getByRole('row', { name: /Drafts accepted/ })
    expect(within(row).getAllByRole('cell')[1]).toHaveTextContent('0% · n = 12')
    expect(screen.getByRole('columnheader', { name: /unknown/i })).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
  })
})
