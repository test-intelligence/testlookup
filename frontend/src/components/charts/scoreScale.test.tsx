/**
 * Issue 992: "All health scores share direction and bands."
 *
 *  1. the bands, table-driven: one answer per score, for the health scale and the risk scale;
 *  2. the direction text: a health score prints "higher is better", a risk score "lower is better";
 *  3. no page keeps edges of its own: the six pages that draw a headline meter, and the components that
 *     colour a 0 to 100 score, read the shared scale (their sources are scanned for a literal edge);
 *  4. confidence is a percentage with a labelled level ("Confidence: high").
 */
import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import ScoreMeter from './ScoreMeter'
import {
  HEALTH_SCORE_BANDS, RISK_SCORE_BANDS, confidenceLevel, confidencePercent, confidenceText, healthBand, riskBand,
  riskBands, scoreBandName, scoreDirectionText, scoreTicks,
} from './scoreScale'

describe('the one scale', () => {
  it('health is higher-is-better at 33 / 66; risk is lower-is-better at 20 / 55', () => {
    expect(HEALTH_SCORE_BANDS).toEqual({ direction: 'higher-is-better', thresholds: [33, 66] })
    expect(RISK_SCORE_BANDS).toEqual({ direction: 'lower-is-better', thresholds: [20, 55] })
  })

  // score, health band, risk band. Every edge, the value under it, and the values the old page scales
  // disagreed on (58, 68, 69, 70; 30, 40).
  it.each([
    [0, 'bad', 'good'],
    [19, 'bad', 'good'],
    [20, 'bad', 'warn'],
    [30, 'bad', 'warn'],
    [32, 'bad', 'warn'],
    [33, 'warn', 'warn'],
    [40, 'warn', 'warn'],
    [54, 'warn', 'warn'],
    [55, 'warn', 'bad'],
    [58, 'warn', 'bad'],
    [65, 'warn', 'bad'],
    [66, 'good', 'bad'],
    [68, 'good', 'bad'],
    [69, 'good', 'bad'],
    [70, 'good', 'bad'],
    [100, 'good', 'bad'],
  ] as const)('a score of %i is %s as health and %s as risk', (score, health, risk) => {
    expect(healthBand(score)).toBe(health)
    expect(riskBand(score)).toBe(risk)
  })

  it('names the band with the page\'s words, at the shared edges', () => {
    const runs = ['Blocked', 'At risk', 'Stable'] as const
    expect([32, 33, 65, 66].map((score) => scoreBandName(score, 'health', runs))).toEqual(['Blocked', 'At risk', 'At risk', 'Stable'])
    expect([19, 20, 54, 55].map((score) => scoreBandName(score, 'risk'))).toEqual(['Go', 'Conditional', 'Conditional', 'No-Go'])
    expect(scoreTicks('health', runs)).toEqual([
      { value: 0, label: 'Blocked' }, { value: 33, label: 'At risk' }, { value: 66, label: 'Stable' }, { value: 100 },
    ])
    expect(scoreTicks('risk')).toEqual([
      { value: 0, label: 'Go' }, { value: 20, label: 'Conditional' }, { value: 55, label: 'No-Go' }, { value: 100 },
    ])
  })

  it('a policy\'s own two risk lines replace the defaults only when both are there and in order', () => {
    expect(riskBands(25, 60)).toEqual({ direction: 'lower-is-better', thresholds: [25, 60] })
    expect(riskBands(25, null)).toBe(RISK_SCORE_BANDS)
    expect(riskBands(60, 25)).toBe(RISK_SCORE_BANDS)
    expect(riskBands(undefined, undefined)).toBe(RISK_SCORE_BANDS)
  })

  it('says which end is good', () => {
    expect(scoreDirectionText('health')).toBe('higher is better')
    expect(scoreDirectionText('risk')).toBe('lower is better')
  })
})

describe('ScoreMeter', () => {
  it('a health score prints "higher is better" beside the number, with the shared scale under the bar', () => {
    render(<ScoreMeter kind="health" label="Pipeline health" score={68} bandNames={['Blocked', 'At risk', 'Stable']} />)
    const block = screen.getByText('Pipeline health').parentElement as HTMLElement
    expect(block).toHaveAttribute('data-score-meter', 'health')
    expect(block).toHaveAttribute('data-score-edges', '33,66')
    expect(block).toHaveAttribute('data-score-band', 'good')
    expect(block.querySelector('[data-score-value]')).toHaveTextContent('68')
    expect(block.querySelector('[data-score-direction]')).toHaveTextContent('higher is better')
    expect(block.querySelector('[data-score-direction]')).toHaveAttribute('data-score-direction', 'higher-is-better')
    expect(block.querySelector('[data-score-pill]')).toHaveTextContent('Stable')
    const meter = screen.getByRole('meter', { name: 'Pipeline health' })
    expect(meter).toHaveAttribute('aria-valuetext', '68 of 100, Stable')
    for (const tick of ['Blocked · 0', 'At risk · 33', 'Stable · 66', '100']) expect(within(meter).getByText(tick)).toBeInTheDocument()
  })

  it('a risk score prints "lower is better", and its scale reads Go / Conditional / No-Go', () => {
    render(<ScoreMeter kind="risk" label="Risk score" score={35} />)
    const block = screen.getByText('Risk score').parentElement as HTMLElement
    expect(block).toHaveAttribute('data-score-meter', 'risk')
    expect(block).toHaveAttribute('data-score-edges', '20,55')
    expect(block).toHaveAttribute('data-score-band', 'warn')
    expect(block.querySelector('[data-score-direction]')).toHaveTextContent('lower is better')
    expect(block.querySelector('[data-score-pill]')).toHaveTextContent('Conditional')
    const meter = screen.getByRole('meter', { name: 'Risk score' })
    for (const tick of ['Go · 0', 'Conditional · 20', 'No-Go · 55', '100']) expect(within(meter).getByText(tick)).toBeInTheDocument()
  })

  it('the same number lands in the same band whatever the page calls it', () => {
    const pages: [string, readonly [string, string, string]][] = [
      ['Pipeline health', ['Blocked', 'At risk', 'Stable']],
      ['Queue health', ['Blocked', 'At risk', 'Healthy']],
      ['Stability score', ['Block', 'At risk', 'Stable']],
      ['Coverage health score', ['Block', 'At risk', 'Healthy']],
      ['Trend confidence', ['Low', 'Moderate', 'High']],
    ]
    render(<>{pages.map(([label, names]) => <ScoreMeter key={label} kind="health" label={label} score={68} bandNames={names} />)}</>)
    const blocks = pages.map(([label]) => screen.getByText(label).parentElement as HTMLElement)
    expect(blocks.map((block) => block.getAttribute('data-score-band'))).toEqual(['good', 'good', 'good', 'good', 'good'])
    expect(blocks.map((block) => block.getAttribute('data-score-edges'))).toEqual(Array(5).fill('33,66'))
    expect(blocks.map((block) => block.querySelector('[data-score-pill]')?.textContent)).toEqual(['Stable', 'Healthy', 'Stable', 'Healthy', 'High'])
    expect(screen.getAllByText('higher is better')).toHaveLength(5)
  })

  it('a score that was not measured is a dash and an empty track, never a 0', () => {
    const { container } = render(<ScoreMeter kind="health" label="Queue health" score={null} pill="Pending" />)
    expect(container.querySelector('[data-score-value]')).toHaveTextContent('—')
    expect(container.querySelector('[data-score-meter]')).toHaveAttribute('data-score-band', 'none')
    expect(screen.queryByRole('meter')).toBeNull()
    expect(screen.getByRole('img', { name: 'Queue health: not measured' })).toBeInTheDocument()
    // The direction is still said: the reader learns the scale before the first score arrives.
    expect(screen.getByText('higher is better')).toBeInTheDocument()
  })

  it('a page\'s verdict word or its own chip can stand in the pill; the band is still the score\'s', () => {
    render(<ScoreMeter kind="risk" label="Risk score" score={60} pill={<b data-testid="chip">No-Go</b>} pillText="No-Go" />)
    expect(screen.getByTestId('chip')).toBeInTheDocument()
    expect(screen.getByRole('meter', { name: 'Risk score' })).toHaveAttribute('aria-valuetext', '60 of 100, No-Go')
    expect(screen.getByText('Risk score').parentElement).toHaveAttribute('data-score-band', 'bad')
  })
})

// ── No page keeps a scale of its own ────────────────────────────────────────────────────────────────────────

const SOURCES = import.meta.glob(
  [
    '/src/pages/RunsPage.tsx', '/src/pages/TrendsPage.tsx', '/src/pages/FailureAnalysisPage.tsx',
    '/src/pages/CoveragePage.tsx', '/src/pages/DefectsPage.tsx', '/src/pages/RunIntelligencePage.tsx',
    '/src/pages/ReleaseGatePage.tsx', '/src/pages/test-management/tmUi.tsx', '/src/components/ai/CriticalityMatrix.tsx',
  ],
  { query: '?raw', import: 'default', eager: true },
) as Record<string, string>

/** Comments say what the edges used to be; only code is scanned. */
const code = (source: string) => source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '')

describe('no page keeps band edges of its own', () => {
  const files = Object.keys(SOURCES).sort()

  it('scans the nine files that draw a 0 to 100 score', () => {
    expect(files).toHaveLength(9)
  })

  it.each(files)('%s reads the shared scale', (file) => {
    expect(SOURCES[file]).toMatch(/from '@\/components\/charts\/(scoreScale|ScoreMeter)'/)
  })

  it.each(files)('%s compares no score with a literal edge', (file) => {
    const source = code(SOURCES[file])
    // `score >= 70`, `model.composite < 33`, `composite >= 66`: the comparisons the pages used to make.
    expect(source.match(/\b(score|composite)\s*(>=|<=|<|>)\s*(20|30|33|40|50|55|60|66|70|80)\b/gi) ?? []).toEqual([])
    // `{ value: 70, label: 'Healthy' }`: a hand-written tick at a band edge.
    expect(source.match(/value:\s*(20|30|33|40|55|60|66|70),\s*label:/g) ?? []).toEqual([])
  })

  it('the two meters still drawn by their pages print the direction from the shared scale', () => {
    expect(SOURCES['/src/pages/DefectsPage.tsx']).toContain("{scoreDirectionText('health')}")
    expect(SOURCES['/src/pages/RunIntelligencePage.tsx']).toContain("{scoreDirectionText('risk')}")
    expect(SOURCES['/src/components/ai/CriticalityMatrix.tsx']).toContain("{scoreDirectionText('risk')}")
  })
})

describe('confidence is a percentage with a labelled level', () => {
  it.each([
    [0.71, 71], [0.7, 70], [1, 100], [0, 0], [82, 82], ['82%', 82], [140, 100], [-3, 0],
  ] as const)('%s reads %i%%', (value, percent) => {
    expect(confidencePercent(value)).toBe(percent)
  })

  it('no confidence is no number', () => {
    for (const value of [null, undefined, Number.NaN, 'n/a']) expect(confidencePercent(value)).toBeNull()
  })

  it.each([[100, 'high'], [80, 'high'], [79, 'medium'], [60, 'medium'], [59, 'low'], [0, 'low']] as const)(
    '%i%% is %s', (percent, level) => {
      expect(confidenceLevel(percent)).toBe(level)
    },
  )

  it('the chip always says what it is', () => {
    expect(confidenceText('high')).toBe('Confidence: high')
    expect(confidenceText('HIGH', 82)).toBe('Confidence: high (82%)')
    expect(confidenceText(null, 71)).toBe('Confidence: medium (71%)')
    expect(confidenceText('unknown')).toBe('Confidence: not measured')
  })
})
