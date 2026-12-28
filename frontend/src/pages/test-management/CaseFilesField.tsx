/**
 * TM-6 L4 — the files of a test case in its form. A file is sent when it is
 * chosen or dropped, and is the test case's once the form is saved: a file that
 * is taken out here stays on the earlier versions.
 */
import { useState } from 'react'
import { clsx } from 'clsx'
import { useCaseFileRules } from '@/hooks/useCaseFileRules'
import type { TestCaseFile } from '@/types/test-library'
import { AttachButton, FileRow, useFileDrop } from './StoredFiles'
import { useCaseContent } from './caseContent'
import { readCaseFile, sendCaseFiles } from './fileActions'
import { DROP_TEXT, caseLimits, chooseFiles } from './fileModel'

type Change = (files: TestCaseFile[]) => TestCaseFile[]

export default function CaseFilesField({ projectId, files, onChange, onSending, labelClassName }: {
  projectId: string | null
  files: readonly TestCaseFile[]
  onChange: (change: Change) => void
  /** While files are sent the form is not to be saved: it would be saved without them. */
  onSending: (sending: boolean) => void
  labelClassName: string
}) {
  const { files: enabled } = useCaseContent()
  const { data: rules } = useCaseFileRules(projectId, enabled)
  const [sending, setSending] = useState<string | null>(null)
  const [problems, setProblems] = useState<string[]>([])
  const limits = rules ? caseLimits(rules) : null
  const canAdd = limits !== null && projectId !== null && files.length < limits.most

  async function add(chosen: File[]) {
    if (chosen.length === 0 || !limits || !projectId) return
    const { accepted, problems: notSent } = chooseFiles(chosen, files.length, limits)
    setProblems(notSent)
    if (accepted.length === 0) return
    onSending(true)
    const answer = await sendCaseFiles(projectId, accepted, (n) => setSending(accepted.length === 1 ? 'Attaching…' : `Attaching ${n} of ${accepted.length}…`))
    if (answer.added.length > 0) onChange((was) => [...was, ...answer.added])
    setProblems([...notSent, ...answer.problems])
    setSending(null)
    onSending(false)
  }
  const { over, handlers } = useFileDrop(canAdd && sending === null, (dropped) => void add(dropped))

  if (files.length === 0 && !enabled) return null
  return (
    <div
      role="group" aria-label="Files" data-case-files-field="" {...handlers}
      className={clsx('flex flex-col gap-1.5', over && 'rounded-md outline-dashed outline-1 outline-offset-4 outline-[var(--color-accent)]')}
    >
      <p className={clsx('m-0', labelClassName)}>Files</p>
      {files.length > 0 && (
        <ul aria-label="Files" className="m-0 list-none space-y-1 pl-0">
          {files.map((file) => (
            <FileRow
              key={file.id} file={file} read={() => readCaseFile(file)}
              onRemove={{ disabled: sending !== null, run: () => { onChange((was) => was.filter((one) => one.id !== file.id)); return true } }}
            />
          ))}
        </ul>
      )}
      {canAdd && (
        <div className="-ml-2 flex flex-wrap items-center gap-1">
          <AttachButton limits={limits} disabled={sending !== null} busyText={sending} onFiles={(chosen) => void add(chosen)} />
          <span className="ml-2 text-xs text-[var(--color-text-muted)]">{over ? DROP_TEXT : 'You can also drop files here.'}</span>
        </div>
      )}
      {problems.map((sentence) => <p key={sentence} role="alert" className="m-0 text-xs text-[var(--ui-danger-ink)] [overflow-wrap:anywhere]">{sentence}</p>)}
    </div>
  )
}
