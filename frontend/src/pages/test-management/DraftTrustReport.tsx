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
      <table className="w-full text-left text-sm" aria-label="Trust report by PR author">
        <thead><tr>
          <th scope="col" className="py-2 pr-4">Measure</th>
          {groups.map(group => <th scope="col" className="pr-4 capitalize" key={group.authorship}>{group.authorship}</th>)}
        </tr></thead>
        <tbody>
          {(Object.keys(labels) as (keyof typeof labels)[]).map(key =>
            <tr className="border-t border-[var(--color-border)]" key={key}>
              <th className="py-2 pr-4 font-medium" scope="row">{labels[key]}</th>
              {groups.map(group => <td className="min-w-36 py-1 pr-4" key={group.authorship}>
                <Measure rate={group[key]} />
                {key === 'post_merge' && <span className="text-xs">Defects {group.linked_defects}</span>}
              </td>)}
            </tr>)}
        </tbody>
      </table>
    </div>
    <p className="mt-2 text-xs text-[var(--color-text-muted)]">
      Fault samples count checked file revisions. Retirements and later rejections follow cases accepted in this period.
      Post-merge links require a test execution on the merge commit. A link alone does not establish cause.
      Expired or erased authorship appears under unknown.
    </p>
  </details>
}
