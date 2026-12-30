import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { StructuredReportDetail } from './AgentStatusPage'

describe('TL-06 final decision report formatting', () => {
  it.each(['\n\n', '\\n\\n'])('keeps the heading separate from paragraphs with separator %j', separator => {
    const markdown = [
      '## Final Decision Intelligence',
      '**Report status:** READY',
      '**Evidence bundle:** `synthetic-digest`',
    ].join(separator)
    const { container } = render(<StructuredReportDetail markdown={markdown} hasPanel={false} />)
    expect(container.querySelector('summary')).toHaveTextContent(/^Final Decision Intelligence$/)
    expect(screen.getByText('Report status:')).toBeInTheDocument()
    expect(screen.getByText('READY')).toBeInTheDocument()
    expect(screen.getByText('synthetic-digest')).toBeInTheDocument()
    expect(container.textContent).not.toContain('\\n')
  })

  it('preserves literal backslashes in ordinary test evidence', () => {
    render(<StructuredReportDetail markdown={'## Evidence\nLiteral \\n sequence'} hasPanel={false} />)
    expect(screen.getByText('Literal \\n sequence')).toBeInTheDocument()
  })
})
