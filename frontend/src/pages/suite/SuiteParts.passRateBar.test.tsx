/**
 * Issue 1075 (issue 986's remainder): the pass-rate cell draws a bar and a number. The bar is a mark and keeps the
 * bright status colour; the number is a word and reads the ink (the bright failed colour is 3.9-4.4:1 on a dark card).
 */
import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { PassRateBar } from './SuiteParts'

function paint(rate: number): { fill: string; ink: string; text: string } {
  const { container } = render(<PassRateBar rate={rate} />)
  const bar = container.querySelector('.h-full.rounded-full') as HTMLElement
  const number = container.querySelector('span') as HTMLElement
  return { fill: bar.style.backgroundColor, ink: number.style.color, text: number.textContent ?? '' }
}

describe('PassRateBar', () => {
  it.each([
    [95, 'passed'],
    [90, 'passed'],
    [89.9, 'broken'],
    [70, 'broken'],
    [69.9, 'failed'],
    [0, 'failed'],
  ])('a rate of %s: the bar is the bright %s colour and the number is its ink', (rate, band) => {
    const { fill, ink, text } = paint(rate)
    expect(fill).toBe(`var(--status-${band})`)
    expect(ink).toBe(`var(--status-${band}-ink)`)
    expect(text).toBe(`${rate.toFixed(1)}%`)
  })
})
