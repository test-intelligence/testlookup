/**
 * A term in an on-screen sentence that opens its glossary entry (issue 991).
 *
 * The app's tips are sentences on the page (a card's description, an empty state); a `title` tooltip cannot
 * hold a link. Where such a sentence uses a term the glossary defines, the term itself is this link: it opens
 * the help drawer on the glossary at the term's letter, without leaving the page.
 *
 * `term` is the glossary's own name for the entry ("Legal hold"); the children are the words as the sentence
 * has them ("legal hold"). `glossary.test.tsx` fails on a `term` the glossary does not define.
 */
import type { ReactNode } from 'react'
import { openHelp } from '@/store/helpStore'
import { GLOSSARY_TOPIC, glossaryAnchor } from './glossary'

interface GlossaryLinkProps {
  term: string
  children?: ReactNode
}

export default function GlossaryLink({ term, children }: GlossaryLinkProps) {
  return (
    <button
      type="button"
      data-glossary-term={term}
      title={`Glossary: ${term}`}
      onClick={() => openHelp(GLOSSARY_TOPIC, glossaryAnchor(term))}
      className="underline decoration-dotted underline-offset-2 hover:text-[var(--color-text)]"
    >
      {children ?? term}
    </button>
  )
}
