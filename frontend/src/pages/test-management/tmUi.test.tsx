/**
 * Issue 992: the test-case quality score is banded on the one health scale (33 / 66, higher is better).
 * It drew its own 60 / 80, so a 70 was amber here and green on every other page.
 */
import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { QualityScore } from './tmUi'

describe('QualityScore', () => {
  it.each([
    [20, 'bad'], [32, 'bad'], [33, 'warn'], [65, 'warn'], [66, 'good'], [70, 'good'], [95, 'good'],
  ])('%i is in the %s band', (score, band) => {
    const { container } = render(<QualityScore score={score} />)
    const node = container.querySelector('[data-score-band]') as HTMLElement
    expect(node).toHaveAttribute('data-score-band', band)
    expect(node).toHaveTextContent(String(score))
    expect(node).toHaveAttribute('title', `Quality score ${score} of 100 (higher is better)`)
  })

  it('no score is a dash, with no band', () => {
    const { container } = render(<QualityScore />)
    expect(container).toHaveTextContent('—')
    expect(container.querySelector('[data-score-band]')).toBeNull()
  })
})
