/**
 * "Compare versions" on a test case's History tab (TM-3 V6): pick any two of
 * the versions listed and read what changed from one to the other. The versions
 * are already on the page, so nothing is requested. `GET /cases/{id}/diff`
 * gives the same answer to a script.
 */
import { useId, useState } from 'react'
import type { TestCaseVersion } from '@/types/test-management'
import CaseChangeList from './CaseChangeList'
import { diffVersions, hasMaskedParameter, type DiffOptions } from './caseHistoryModel'

interface CaseVersionCompareProps {
  /** Newest first, more than two. */
  versions: TestCaseVersion[]
  options: DiffOptions
}

const SELECT = 'input w-auto max-w-[18rem] py-1 text-xs'

function optionText(version: TestCaseVersion): string {
  return version.label ? `v${version.version} (${version.label})` : `v${version.version}`
}

export default function CaseVersionCompare({ versions, options }: CaseVersionCompareProps) {
  const fromId = useId()
  const toId = useId()
  const [open, setOpen] = useState(false)
  const [from, setFrom] = useState<number | null>(null)
  const [to, setTo] = useState<number | null>(null)

  const find = (n: number | null) => versions.find((v) => v.version === n)
  // The oldest against the newest until someone chooses.
  const before = find(from) ?? versions[versions.length - 1]
  const after = find(to) ?? versions[0]
  if (!before || !after) return null

  if (!open) {
    return (
      <button type="button" className="text-xs text-[var(--color-accent-ink)] hover:underline" aria-expanded={false} onClick={() => setOpen(true)}>
        Compare two versions
      </button>
    )
  }
  // `changed_fields` says what a version changed since the one before it, not since the one chosen here.
  const changes = diffVersions(before, { ...after, changed_fields: undefined }, options)
  const masked = hasMaskedParameter(before) || hasMaskedParameter(after)
  const picker = (id: string, label: string, value: number, choose: (n: number) => void) => (
    <span className="flex items-center gap-1.5">
      <label htmlFor={id} className="text-xs text-[var(--color-text-muted)]">{label}</label>
      <select id={id} className={SELECT} value={value} onChange={(event) => choose(Number(event.target.value))}>
        {versions.map((v) => <option key={v.id} value={v.version}>{optionText(v)}</option>)}
      </select>
    </span>
  )
  return (
    <section
      className="rounded-lg border border-[var(--color-border)] bg-[var(--color-bg)] p-4 space-y-3"
      aria-label="Compare two versions"
      data-version-compare=""
    >
      <div className="flex flex-wrap items-center gap-3">
        {picker(fromId, 'From', before.version, setFrom)}
        {picker(toId, 'To', after.version, setTo)}
        <button type="button" className="btn-secondary px-3 py-1 text-xs" onClick={() => { setFrom(after.version); setTo(before.version) }}>
          Swap
        </button>
        <button type="button" className="ml-auto text-xs text-[var(--color-accent-ink)] hover:underline" onClick={() => setOpen(false)}>
          Close
        </button>
      </div>
      {changes.length > 0 ? (
        <CaseChangeList changes={changes} testId="version-compare-changes" />
      ) : (
        <p className="m-0 text-xs text-[var(--color-text-secondary)]">
          {before.version === after.version ? 'Choose two different versions.' : `v${before.version} and v${after.version} read the same.`}
        </p>
      )}
      {masked && before.version !== after.version && (
        <p className="m-0 text-2xs text-[var(--color-text-muted)]">Masked parameter values are not compared.</p>
      )}
    </section>
  )
}
