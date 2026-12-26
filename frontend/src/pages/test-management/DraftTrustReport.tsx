import { Table, Td, Th, Tr } from '@/components/ui/Table'
import type { TrustGroup, TrustRate } from '@/services/pullRequests'

const labels = {
  accepted: 'Drafts accepted',
  caught_faults: 'Injected faults detected',
  confirmed: 'Bug reports confirmed',
  removed: 'Later retired',
  rejected_later: 'Rejected after acceptance',
  post_merge: 'Merged PRs with linked defects',
} as const

function Measure({ rate }: { rate: TrustRate }) {
  return <div className="tabular-nums">
    <span>{rate.count} of {rate.total}</span>
    <span className="block text-xs text-[var(--color-text-muted)]">
      {rate.percent == null ? 'Too few samples' : `${rate.percent}%`} · n = {rate.samples}
    </span>
  </div>
}

export default function DraftTrustReport({ groups }: { groups: TrustGroup[] }) {
  return <details className="rounded-md border border-[var(--color-border)] p-3">
    <summary className="cursor-pointer font-semibold">Trust report by PR author</summary>
    <p className="my-2 text-xs text-[var(--color-text-muted)]">
      Rates need at least {groups[0].accepted.minimum} samples in each group. The report cannot change review requirements.
    </p>
    <div className="overflow-x-auto">
      <Table density="dense" aria-label="Trust report by PR author">
        <thead><Tr interactive={false}>
          <Th>Measure</Th>
          {groups.map(group => <Th numeric key={group.authorship}>{group.authorship}</Th>)}
        </Tr></thead>
        <tbody>
          {(Object.keys(labels) as (keyof typeof labels)[]).map(key =>
            <Tr interactive={false} key={key}>
              <Th scope="row">{labels[key]}</Th>
              {groups.map(group => <Td numeric className="min-w-36" key={group.authorship}>
                <Measure rate={group[key]} />
                {key === 'post_merge' && <span className="text-xs">Defects {group.linked_defects}</span>}
              </Td>)}
            </Tr>)}
        </tbody>
      </Table>
    </div>
    <p className="mt-2 text-xs text-[var(--color-text-muted)]">
      Fault samples count checked file revisions. Retirements and later rejections follow cases accepted in this period.
      Post-merge links require a test execution on the merge commit. A link alone does not establish cause.
      Expired or erased authorship appears under unknown.
    </p>
  </details>
}
