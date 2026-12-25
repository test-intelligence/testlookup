import { useState } from 'react'
import DescriptionGeneration from './DescriptionGeneration'
import Tabs from '@/components/ui/Tabs'
import type { InlineSlot } from '@/components/ui/inPage/useInlineSlot'
import KnowledgeGenerationTab from './KnowledgeGenerationTab'
import { ModalWrap } from './tmUi'

/**
 * AI generation, one entry point (UX redesign P4 item 7). Two sources:
 *
 *  - From a description: a requirement, a module or code path, or a defect,
 *    described in words; generated in the background and saved as drafts.
 *    (The Cases tab's "Generate test cases" card offered these three as
 *    separate paths, each opening this same form.)
 *  - From documents: the knowledge-base generation flow (pick sources,
 *    preview evidence, generate, review) — the same component as the More ▾
 *    › Knowledge tab, so it behaves identically in both places.
 *
 * It renders in the page (W27b PAN-05): the Cases tab opens it between its
 * alerts and the cases row, through `ModalWrap`'s in-page section.
 */
export type GenerateSource = 'description' | 'documents'

interface AIGenerateModalProps {
  projectId: string
  onClose: () => void
  /** Which source the modal opens on (default: a description). */
  initialSource?: GenerateSource
  /** The Cases tab's form slot (shared with New test case: one form at a time, asking before a replace). */
  slot?: InlineSlot
}

export default function AIGenerateModal({ projectId, onClose, initialSource = 'description', slot }: AIGenerateModalProps) {
  const [source, setSource] = useState<GenerateSource>(initialSource)
  return (
    <ModalWrap onClose={onClose} title="AI Generate Test Cases" width={source === 'documents' ? 'max-w-4xl' : 'max-w-2xl'} slot={slot}>
      <div className="space-y-4">
        <Tabs<GenerateSource>
          ariaLabel="Generate from"
          value={source}
          onChange={setSource}
          items={[
            { id: 'description', label: 'From a description' },
            { id: 'documents', label: 'From documents' },
          ]}
        />
        <div hidden={source !== 'description'}>
          <DescriptionGeneration key={projectId} projectId={projectId} onClose={onClose} />
        </div>
        {source === 'documents' && <div data-generate-source="documents"><KnowledgeGenerationTab /></div>}
      </div>
    </ModalWrap>
  )
}
