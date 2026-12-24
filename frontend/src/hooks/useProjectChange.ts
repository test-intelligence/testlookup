import { useEffect, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import { useProjectStore } from '@/store/projectStore'

function usePreviousProjectId() {
  const activeProjectId = useProjectStore(s => s.activeProjectId)
  const previousProjectIdRef = useRef(activeProjectId)
  return { activeProjectId, previousProjectIdRef }
}

/**
 * Leaves the page of one run (or test) for `targetPath` when another project is selected.
 *
 * Inside the switch, not in an effect after it: a search result of another project selects that project and then
 * opens its own page, which an effect would replace with `targetPath`.
 *
 * `ownProjectId`: the project of what the page shows, once known. Selecting that one keeps the page (D-102).
 */
export function useProjectChangeRedirect(targetPath: string, enabled = true, ownProjectId?: string | null) {
  const navigate = useNavigate()

  useEffect(() => {
    if (!enabled) return
    return useProjectStore.subscribe(({ activeProjectId }, before) => {
      if (activeProjectId !== before.activeProjectId && activeProjectId !== ownProjectId) {
        navigate(targetPath, { replace: true })
      }
    })
  }, [enabled, navigate, ownProjectId, targetPath])
}

export function useProjectChangeReset(onChange: () => void, enabled = true) {
  const { activeProjectId, previousProjectIdRef } = usePreviousProjectId()
  const onChangeRef = useRef(onChange)

  useEffect(() => {
    onChangeRef.current = onChange
  }, [onChange])

  useEffect(() => {
    if (!enabled) {
      previousProjectIdRef.current = activeProjectId
      return
    }

    const projectChanged = previousProjectIdRef.current !== activeProjectId
    previousProjectIdRef.current = activeProjectId

    if (projectChanged) {
      onChangeRef.current()
    }
  }, [activeProjectId, enabled, previousProjectIdRef])
}
