/**
 * Issue 999 — the in-app guide's search, on the page: heading matches first,
 * each result with the words around its match, and a result's link lands on a
 * heading the page really renders.
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { describe, expect, it } from 'vitest'

import DocsPage from './DocsPage'
import { searchDocs } from '@/components/help/docSearch'
import { DOC_PAGES } from '@/content/guide/manifest'

function Where() {
  const { pathname, hash } = useLocation()
  return <output data-testid="where">{pathname}{hash}</output>
}

function renderDocs(path = '/docs/faq') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/docs" element={<><DocsPage /><Where /></>} />
        <Route path="/docs/:docId" element={<><DocsPage /><Where /></>} />
      </Routes>
    </MemoryRouter>,
  )
}

const sidebar = () => screen.getByRole('navigation', { name: 'Documentation sections' })
const box = () => screen.getByRole('searchbox', { name: 'Filter documentation' })
const results = () => Array.from(sidebar().querySelectorAll<HTMLAnchorElement>('[data-doc-result]'))
const type = (text: string) => fireEvent.change(box(), { target: { value: text } })

describe('DocsPage — search results (issue 999)', () => {
  it('lists the matches best first: every heading match above every text match', () => {
    renderDocs()
    expect(results()).toEqual([])
    type('quarantine')

    const kinds = results().map((link) => link.getAttribute('data-doc-result-kind'))
    expect(kinds.length).toBeGreaterThan(5)
    expect(kinds.length).toBeLessThan(DOC_PAGES.length)
    expect(kinds[0]).toBe('heading')
    expect(kinds.lastIndexOf('heading')).toBeLessThan(kinds.indexOf('text'))
    expect(sidebar().querySelector('[data-doc-result-count]')).toHaveTextContent(`${kinds.length} topics`)
    // The topic buttons give way to the results while something is typed.
    expect(within(sidebar()).queryAllByRole('button')).toEqual([])
  })

  it('a heading result names its topic and heading, marks the words, and links to the heading', () => {
    renderDocs()
    type('Quarantine')
    const flaky = sidebar().querySelector('[data-doc-result="flaky"]') as HTMLAnchorElement
    expect(flaky).toHaveAttribute('href', '/docs/flaky#quarantine-on-the-flaky-tests-page')
    const title = flaky.querySelector('[data-doc-result-title]') as HTMLElement
    expect(title).toHaveTextContent('Flaky tests › , Quarantine on the Flaky tests page')
    expect(title.querySelector('mark')).toHaveTextContent('Quarantine')
    expect(flaky.querySelector('[data-doc-result-snippet]')?.textContent?.trim()).not.toBe('')
  })

  it('a text result shows the words around the match, the match marked', () => {
    renderDocs()
    type('ten minutes')
    const expected = searchDocs('ten minutes')
    expect(results().map((link) => link.getAttribute('href'))).toEqual(expected.map((r) => r.href))
    const started = sidebar().querySelector('[data-doc-result="getting-started"]') as HTMLAnchorElement
    const snippet = started.querySelector('[data-doc-result-snippet]') as HTMLElement
    expect(snippet.querySelector('mark')).toHaveTextContent('ten minutes')
    // Words on both sides of the match, not the match alone.
    expect(snippet.textContent).toMatch(/\S+ ten minutes\S* \S+/)
    expect(sidebar().querySelector('[data-doc-result="legal"]')).toBeNull()
  })

  it('following a result opens its topic at a heading the page renders, and keeps the results', () => {
    renderDocs()
    type('quarantine')
    const flaky = sidebar().querySelector('[data-doc-result="flaky"]') as HTMLAnchorElement
    fireEvent.click(flaky)

    expect(screen.getByTestId('where')).toHaveTextContent('/docs/flaky#quarantine-on-the-flaky-tests-page')
    const heading = document.getElementById('quarantine-on-the-flaky-tests-page')
    expect(heading).not.toBeNull()
    expect(heading).toHaveTextContent('Quarantine on the Flaky tests page')
    expect(screen.getByRole('article', { name: 'Flaky tests' }).contains(heading)).toBe(true)
    expect(box()).toHaveValue('quarantine')
    expect(results().length).toBeGreaterThan(5)
  })

  it('every heading result of a search lands on an element of its topic', () => {
    const anchored = searchDocs('api key').flatMap((r) => (r.heading ? [{ topic: r.page.id, id: r.heading.id, href: r.href }] : []))
    expect(anchored.length).toBeGreaterThan(3)
    for (const result of anchored) {
      const { unmount } = renderDocs(`/docs/${result.topic}`)
      expect(document.getElementById(result.id), result.href).not.toBeNull()
      unmount()
    }
  })

  it('no match says so, keeps what is being read, and clearing the box brings the topics back', () => {
    renderDocs()
    const topics = within(sidebar()).getAllByRole('button').length
    expect(topics).toBe(DOC_PAGES.length)
    type('zzqx-not-a-word')
    expect(results()).toEqual([])
    expect(sidebar()).toHaveTextContent('No topic matches “zzqx-not-a-word”.')
    expect(screen.getByRole('article', { name: 'Frequently asked questions' })).toBeInTheDocument()
    type('')
    expect(within(sidebar()).getAllByRole('button')).toHaveLength(topics)
  })
})
