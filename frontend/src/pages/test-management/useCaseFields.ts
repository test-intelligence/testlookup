/**
 * TM-6 L3 — what the Cases tab does with a project's own fields: the ones in
 * use, and the list's filter by them as it may be sent. The tab keeps the
 * filter itself in the URL with its others.
 */
import { useEffect, useMemo } from 'react'
import { useTestCaseFields } from '@/hooks/useTestCaseFields'
import type { CaseFilterState } from './caseFilterState'
import { activeFields, usableFieldFilters } from './customFieldModel'

const NONE: readonly string[] = []

export function useCaseFields({ enabled, projectId, filters, applyFilters }: {
  /** The `test_case_custom_fields` flag. */
  enabled: boolean
  projectId: string | null
  filters: CaseFilterState
  applyFilters: (next: CaseFilterState) => void
}) {
  const on = enabled && Boolean(projectId)
  const { data, error, isValidating } = useTestCaseFields(projectId, on)
  const items = useMemo(() => activeFields(data?.items), [data])
  const wanted = on ? filters.customFields : NONE
  const usable = useMemo(() => (data ? usableFieldFilters(items, wanted) : wanted), [data, items, wanted])
  // A field that was removed, or another project's: its filter goes, so the list never answers a refusal.
  const lost = Boolean(data) && !isValidating && usable.length < wanted.length
  useEffect(() => {
    if (lost) applyFilters({ ...filters, customFields: [...usable] })
  }, [applyFilters, filters, lost, usable])

  return {
    /** The project may have fields: they are on, and it is one project. */
    on,
    /** The fields in use, in the project's order. */
    items,
    /** The project's fields are read, and it has none in use. */
    none: Boolean(data) && items.length === 0,
    /** The filter as the list and the exports take it. */
    filter: usable,
    /** False while it is not known whether the project has the fields the address names. */
    ready: wanted.length === 0 || Boolean(data) || Boolean(error),
  }
}
