/**
 * Where a term's glossary entry is (issue 991).
 *
 * The glossary is the guide's `concepts` page: one alphabetical list under a heading per letter (`### A` …),
 * so a term's entry is under its first letter. `glossary.test.tsx` holds every link to it, on screen and in the
 * guide, to a term the glossary defines under that letter.
 */

/** The guide page that holds the glossary (an id in `content/guide/manifest.ts`). */
export const GLOSSARY_TOPIC = 'concepts'

/** The anchor of the letter a term is filed under: "Legal hold" → `l`. */
export function glossaryAnchor(term: string): string {
  return term.trim().charAt(0).toLowerCase()
}

/** The entry's address in the full documentation. */
export function glossaryHref(term: string): string {
  return `/docs/${GLOSSARY_TOPIC}#${glossaryAnchor(term)}`
}
