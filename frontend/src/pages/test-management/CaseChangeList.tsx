/**
 * What changed between two versions of a test case, as before → after lines:
 * steps by position, parameters by name (a masked value is never shown),
 * requirement links by key, the project's own fields, shared steps and files by name. Used by the History tab's
 * cards, its "Compare with current" block and its comparison of any two versions.
 */
import type {
  CustomFieldChange, FieldChange, FileChange, ParameterChange, RequirementChange, SharedStepsChange, StepChange,
} from './caseHistoryModel'
import { DiffOneSide, DiffPair } from './historyDiff'

function stepLine(change: StepChange) {
  const key = `step-${change.position}-${change.kind}-${change.part ?? ''}`
  if (change.kind === 'added') return <DiffOneSide key={key} label={`Step ${change.position} added`} value={change.after} />
  if (change.kind === 'removed') return <DiffOneSide key={key} label={`Step ${change.position} removed`} />
  return (
    <DiffPair
      key={key}
      label={`Step ${change.position} ${change.part === 'expected' ? 'expected' : 'action'}`}
      before={change.before}
      after={change.after}
      long={(change.before?.length ?? 0) > 60 || (change.after?.length ?? 0) > 60}
    />
  )
}

function parameterLine(change: ParameterChange) {
  const key = `param-${change.name}-${change.kind}`
  if (change.kind === 'masked') return <DiffOneSide key={key} label={`Parameter ${change.name}: masked value changed`} />
  if (change.kind === 'added') return <DiffOneSide key={key} label={`Parameter ${change.name} added`} value={change.after} />
  if (change.kind === 'removed') return <DiffOneSide key={key} label={`Parameter ${change.name} removed`} />
  return <DiffPair key={key} label={`Parameter ${change.name}`} before={change.before} after={change.after} />
}

const LINK_WORDS: Record<string, string> = {
  verifies: 'verifies', partially_verifies: 'partly verifies', related: 'related',
}
const linkWords = (type: string | undefined) => LINK_WORDS[type ?? ''] ?? (type ?? '').replace(/_/g, ' ')

function requirementLine(change: RequirementChange) {
  const key = `requirement-${change.requirement}-${change.kind}`
  if (change.kind === 'added') return <DiffOneSide key={key} label={`Requirement ${change.requirement} linked`} value={linkWords(change.after)} />
  if (change.kind === 'removed') return <DiffOneSide key={key} label={`Requirement ${change.requirement} unlinked`} />
  return <DiffPair key={key} label={`Requirement ${change.requirement}`} before={linkWords(change.before)} after={linkWords(change.after)} />
}

function customFieldLine(change: CustomFieldChange) {
  const long = change.before.length > 60 || change.after.length > 60
  return <DiffPair key={`field-${change.key}`} label={change.name} before={change.before} after={change.after} long={long} />
}

function sharedStepsLine(change: SharedStepsChange) {
  const key = `shared-${change.name}`
  const label = `Shared steps ${change.name}`
  if (change.before === null) return <DiffOneSide key={key} label={`${label} added`} value={`version ${change.after}`} />
  if (change.after === null) return <DiffOneSide key={key} label={`${label} no longer used`} />
  return <DiffPair key={key} label={label} before={`version ${change.before}`} after={`version ${change.after}`} />
}

const fileLine = (change: FileChange, at: number) => (
  <DiffOneSide key={`file-${at}-${change.name}`} label={`File ${change.name} ${change.kind}`} />
)

export default function CaseChangeList({ changes, testId }: { changes: FieldChange[]; testId: string }) {
  return (
    <ul className="m-0 space-y-1 pl-0 list-none text-xs text-[var(--color-text)]" data-testid={testId}>
      {changes.map((change) => {
        if (change.steps) return [...(change.sharedSteps ?? []).map(sharedStepsLine), ...change.steps.map(stepLine)]
        if (change.files) return change.files.map(fileLine)
        if (change.parameters) return change.parameters.map(parameterLine)
        if (change.requirements) return change.requirements.map(requirementLine)
        if (change.customFields) return change.customFields.map(customFieldLine)
        return <DiffPair key={change.key} label={change.label} before={change.before} after={change.after} long={change.long} />
      })}
    </ul>
  )
}
