/**
 * TM-1 I4 — the import mappings the project saved, and the one this import
 * uses: `draft` is what the page shows, `sent` what the shown check was made
 * with. The saved rows come with the page's saved case views (one request).
 */
import { useCallback, useMemo, useState } from 'react'
import useSWR from 'swr'
import { savedViewsKey } from '@/components/reports/savedViewsModel'
import { listSavedViews, type SavedView } from '@/services/savedViewsService'
import type { ImportMapping } from '@/types/test-library'
import { CASE_VIEW_PAGE } from './caseViewsModel'
import { EMPTY_MAPPING, MAPPING_KIND, sameMapping, savedMapping } from './importMappingModel'

export interface ImportMappingState {
  saved: SavedView[]
  /** The saved mapping this import started from. */
  chosen: SavedView | null
  /** Start from a saved mapping, or from none (`null`); the answer is the new draft. */
  choose: (view: SavedView | null) => ImportMapping
  /** The draft was saved as this row, or its row was deleted (`null`): the draft itself stays. */
  keep: (view: SavedView | null) => void
  draft: ImportMapping
  setDraft: (next: ImportMapping) => void
  /** The draft goes with the next check. */
  markSent: (mapping: ImportMapping) => void
  sent: ImportMapping
  /** The draft differs from what the shown check was made with. */
  unsent: boolean
  /** Read the saved mappings again. */
  reload: () => Promise<unknown>
}

export function useImportMappings(projectId: string): ImportMappingState {
  const { data, mutate } = useSWR(
    savedViewsKey(projectId, CASE_VIEW_PAGE), ([, id]) => listSavedViews(id as string, CASE_VIEW_PAGE), { revalidateOnFocus: false },
  )
  const saved = useMemo(
    () => (data ?? []).filter((view) => view.filters?.kind === MAPPING_KIND).sort((a, b) => a.name.localeCompare(b.name)), [data],
  )
  const [chosen, setChosen] = useState<SavedView | null>(null)
  const [draft, setDraft] = useState(EMPTY_MAPPING)
  const [sent, markSent] = useState(EMPTY_MAPPING)

  const choose = useCallback((view: SavedView | null) => {
    const mapping = view ? savedMapping(view) : EMPTY_MAPPING
    setChosen(view)
    setDraft(mapping)
    return mapping
  }, [])

  return { saved, chosen, choose, keep: setChosen, draft, setDraft, markSent, sent, unsent: !sameMapping(draft, sent), reload: mutate }
}
