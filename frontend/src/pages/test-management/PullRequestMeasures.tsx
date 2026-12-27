import { useState } from 'react'
import { Link } from 'react-router-dom'
import useSWR from 'swr'
import DraftTrustReport from './DraftTrustReport'
import { pullRequests } from '@/services/pullRequests'
import { formatNumber } from '@/utils/formatters'

function duration(seconds: number | null) {
  if (seconds == null) return 'No data'
  if (seconds < 60) return `${Math.round(seconds)} sec`
  if (seconds < 3600) return `${Math.round(seconds / 60)} min`
  if (seconds < 86400) return `${Number((seconds / 3600).toFixed(1))} hr`
  return `${Number((seconds / 86400).toFixed(1))} days`
}

function dollars(amount: number | null) {
  if (amount == null) return 'No data'
  if (amount > 0 && amount < 0.0001) return '< $0.0001'
  const [whole, fraction = ''] = formatNumber(amount, { maximumFractionDigits: 4 }).split('.')
  return `$${whole}.${fraction.padEnd(2, '0')}`
}

export default function PullRequestMeasures({ projectId, settings = '/settings/github' }: { projectId: string; settings?: string }) {
  const [days, setDays] = useState(30)
  const { data, error, mutate } = useSWR(['pr-measures', projectId, days],
    () => pullRequests.measures(projectId, days), { keepPreviousData: false })
  const reasons = Object.entries(data?.rejection_reasons ?? {})
  const muted = 'text-xs text-[var(--color-text-muted)]'
  return <section className="card space-y-3 p-4" aria-label="Draft review measures">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h3 className="font-semibold">Draft review measures</h3>
      <label className="flex items-center gap-2 text-xs">Period
        <select className="input w-auto" value={days} onChange={e => setDays(Number(e.target.value))}>
          {[7, 30, 90, 365].map(n => <option value={n} key={n}>Last {n} days</option>)}
        </select>
      </label>
    </div>
    {error ? <p role="alert">Could not load review measures.
      <button type="button" className="btn-ghost" onClick={() => void mutate()}>Retry</button>
    </p> : !data ? <p role="status">Loading review measures…</p> : <>
      {data.below_limit && <p role="alert" className="rounded border border-[var(--color-border)] p-3">
        Acceptance is below the project target of {data.acceptance_limit}%.
        {' '}<Link className="underline" to={settings}>Check drafting settings</Link>
      </p>}
      <dl className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <div>
          <dt className={muted}>Acceptance</dt>
          <dd className="text-lg font-semibold tabular-nums">{data.acceptance_percent == null
            ? 'No data' : `${Number(data.acceptance_percent.toFixed(1))}%`}</dd>
          {data.acceptance_percent != null && <dd className={muted}>{data.accepted} accepted · {data.rejected} rejected</dd>}
        </div>
        <div>
          <dt className={muted}>Median time to decision</dt>
          <dd className="text-lg font-semibold tabular-nums">{duration(data.median_review_seconds)}</dd>
        </div>
        <div>
          <dt className={muted}>PRs awaiting review</dt>
          <dd className="text-lg font-semibold tabular-nums">{data.unreviewed_prs ?? 'No data'}</dd>
        </div>
        <div>
          <dt className={muted}>Generation cost</dt>
          <dd className="text-lg font-semibold tabular-nums">{dollars(data.cost_usd)}</dd>
          {data.cost_basis && <dd className={muted}>{data.cost_basis === 'unknown'
            ? 'Incomplete usage' : data.cost_basis === 'estimated' ? 'Estimated tokens' : 'Reported tokens'}</dd>}
        </div>
      </dl>
      {data.confirmed_bugs != null && data.dismissed_bugs != null && <p>
        Possible bugs · {data.confirmed_bugs} confirmed · {data.dismissed_bugs} dismissed
      </p>}
      <div className="border-t border-[var(--color-border)] pt-3">
        <h4 className="text-xs font-medium">Rejection reasons</h4>
        {!reasons.length ? <p>{data.acceptance_percent == null ? 'No data' : 'No rejections'}</p>
          : <ul className="mt-1 flex flex-wrap gap-x-4 gap-y-1">{reasons.map(([reason, count]) =>
            <li key={reason}>{reason} · <strong>{count}</strong></li>)}</ul>}
      </div>
      {!!data.trust?.length && <DraftTrustReport groups={data.trust} />}
      {data.authorship_counts && <p>First seen in this period · Agent {data.authorship_counts.agent ?? 0} · Person {data.authorship_counts.person ?? 0} · Unknown {data.authorship_counts.unknown ?? 0}</p>}
      <p className={muted}>Acceptance and review time use decisions in this period. Pending PRs count drafts created in the period that still need a decision. Costs include failed attempts.</p>
    </>}
  </section>
}
