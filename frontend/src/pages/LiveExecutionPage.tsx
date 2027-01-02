/**
 * LiveExecutionPage
 *
 * Real-time dashboard for test runs streaming from the client SDKs.
 *
 * Layout
 * ------
 * ┌─────────────────────────────────────────────────────────────────────┐
 * │  PageHeader (compact, ?) · window · suite · LIVE · last update · WS │
 * ├─────────────────────────────────────────────────────────────────────┤
 * │  Status strip: Current | tests across sessions | Pass rate | bar   │
 * ├─────────────────────────────────────────────────────────────────────┤
 * │  Sessions table (sortable, filterable, paginated)                  │
 * ├─────────────────────────────────────────────────────────────────────┤
 * │  Pipeline events feed (last 200 live events, full width)           │
 * ├─────────────────────────────────────────────────────────────────────┤
 * │  Connect a test runner (collapsed)                                 │
 * └─────────────────────────────────────────────────────────────────────┘
 *
 * The header is the page template's (UX redesign P6): `PageHeader` with the
 * route's help topic; the old title-row chips (project, suite) are its
 * one-line subtitle, and its row carries the toolbar — the shared
 * `WindowPicker` (the completed-sessions window, 24h/7d/14d/30d) where a
 * hand-rolled tab-list picker sat, the suite filter — and the
 * stream's status: the LIVE badge, auto-refresh, last update, socket state.
 *
 * Data sources
 * ------------
 * - SWR polling GET /api/v1/stream/active (5 s interval, 10 s when WS open)
 * - WebSocket   /ws/live/{projectId} (push updates, merges into local state)
 */
import { useState, useMemo, useCallback, useEffect, useRef } from 'react'
import { Link, useLocation } from 'react-router-dom'
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  CircleDot,
  Code2,
  Copy,
  Check,
  Download,
  List,
  Package,
  Pause,
  Radio,
  RefreshCw,
  Search,
  Terminal,
  WifiOff,
  Wifi,
  XCircle,
} from 'lucide-react'
import { clsx } from 'clsx'
import toast from 'react-hot-toast'
import { ALL_PROJECTS_ID, useProjectStore } from '@/store/projectStore'
import { usePageSuiteFilter } from '@/hooks/usePageSuiteFilter'
import { useLiveExecution, computeLiveStats } from '@/hooks/useLiveExecution'
import { LIVE_RESULTS_OMITTED, sessionKey } from '@/hooks/liveFrameModel'
import {
  eventTypeWords,
  sessionLabel,
  sessionOrdinal,
  sessionRunPageId,
  statusWords,
  testsStillToRun,
  windowPhrase,
} from '@/components/live/liveSessionView'
import { runBuildLabel } from '@/utils/runOption'
import { LIVE_FRAME_INTERVAL_MS } from '@/types/liveFrames'
import { useSuiteOptions } from '@/hooks/useSuiteOptions'
import type { LiveSessionState } from '@/types/live-stream'
import { CONNECT_RUNNER_ID } from '@/components/onboarding/cliUploadCommands'
import DataUnavailable from '@/components/ui/DataUnavailable'
import LoadingSpinner from '@/components/ui/LoadingSpinner'
import PageShell from '@/components/layout/PageShell'
import PageHeader from '@/components/ui/PageHeader'
import Pagination from '@/components/ui/Pagination'
import SuiteBadge from '@/components/ui/SuiteBadge'
import SuiteFilterSelect from '@/components/ui/SuiteFilterSelect'
import { Table, Th, ThSort } from '@/components/ui/Table'
import { TimingCell } from '@/components/ui/TimingCell'
import WindowPicker from '@/components/ui/WindowPicker'
import { helpTopicParam } from '@/components/help/helpTopics'
import { formatClock, formatNumber, formatRunWhen } from '@/utils/formatters'
import { suiteMatchesValue } from '@/utils/suiteFilters'
import { isActivelyRunning, isStaleRunning } from '@/utils/liveSessionFreshness'
import { snapToAllowed, useTimeWindowStore } from '@/store/timeWindowStore'
import { copyTextToClipboard } from '@/utils/clipboard'
import { useEffectivePassRateBands } from '@/hooks/useEffectivePassRateBands'
import { bandsTitle, liveChip, passRateTone, type LiveTone, type ReadinessBands } from '@/utils/passRateBands'
import {
  SDK_TABS,
  getAPISnippet,
  getInstallSnippet,
  getRunnerSnippet,
  RUNNERS,
  runnerStepLabel,
  type SDKLang,
} from '@/components/live/sdkSnippets'

// ── Helpers ────────────────────────────────────────────────────────────────

/**
 * W11 GATE-04: a pass rate's colour follows the selected project's policy
 * bands — at or above the GO line, between the lines, the No-Go zone — in the
 * UI inks (a meaning, not a test result's hue).
 */
const PASS_RATE_INK: Record<LiveTone, string> = {
  success: 'text-[var(--ui-success-ink)]',
  warning: 'text-[var(--ui-warning-ink)]',
  danger: 'text-[var(--ui-danger-ink)]',
}
const PASS_RATE_CHIP: Record<Exclude<LiveTone, 'success'>, string> = {
  warning: 'bg-[var(--ui-warning-bg)] text-[var(--ui-warning-ink)] border-[var(--ui-warning-bd)]',
  danger: 'bg-[var(--ui-danger-bg)] text-[var(--ui-danger-ink)] border-[var(--ui-danger-bd)]',
}

function passRateColor(rate: number, bands: ReadinessBands): string {
  return PASS_RATE_INK[passRateTone(rate, bands)]
}

/** The chip beside the pass rate: none at or above the GO line; its title names the bands. */
function PassRateChip({ rate, bands }: { rate: number; bands: ReadinessBands }) {
  const text = liveChip(rate, bands)
  const tone = passRateTone(rate, bands)
  if (!text || tone === 'success') return null
  return (
    <span
      data-live-pass-rate-chip={tone}
      title={bandsTitle(bands)}
      className={clsx('inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium border', PASS_RATE_CHIP[tone])}
    >
      {text}
    </span>
  )
}

function statusDot(status: string) {
  if (status === 'running') return 'bg-[var(--color-bg-hover)] animate-pulse'
  if (status === 'completed') return 'bg-[var(--status-passed)]'
  return 'bg-[var(--color-bg-hover)]'
}

function relativeTime(ts: number): string {
  const diff = Math.floor((Date.now() - ts) / 1000)
  if (diff < 5)  return 'just now'
  if (diff < 60) return `${diff}s ago`
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`
  // Hours, then days: it counted minutes without end ("Last completed 2122m
  // ago"; browser E2E pass, 2026-10-08).
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`
  return `${Math.floor(diff / 86400)}d ago`
}


// ── WS Status badge ────────────────────────────────────────────────────────

function WsStatusBadge({ status }: { status: string }) {
  const configs = {
    // "Connected", not "Live": the page is titled Live (issue 991), and one word has one meaning on a screen.
    open:       { icon: Wifi,    label: 'Connected',   cls: 'text-[var(--status-passed-ink)]' },
    connecting: { icon: Radio,   label: 'Connecting…', cls: 'text-[var(--status-broken-ink)] animate-pulse' },
    error:      { icon: WifiOff, label: 'Error',       cls: 'text-[var(--status-failed-ink)]' },
    closed:     { icon: WifiOff, label: 'Reconnecting…', cls: 'text-[var(--color-text-muted)]' },
  } as const
  const cfg = configs[status as keyof typeof configs] ?? configs.closed
  const Icon = cfg.icon
  return (
    <span className={clsx('flex items-center gap-1.5 text-xs font-medium', cfg.cls)}>
      <Icon className="h-3.5 w-3.5" />
      {cfg.label}
    </span>
  )
}

/** The page's help topic (the header's **?**): `topic#anchor` for the route. */
const HELP_TOPIC = helpTopicParam('/live')

// ── Window ─────────────────────────────────────────────────────────────────
// The cutoff for COMPLETED sessions (active ones always show): 1 = last 24h;
// the rest are day counts. The toolbar's shared `WindowPicker` offers these
// and keeps the choice in the global time-window store, so a window picked
// here follows the reader to /runs, /overview, /trends… and back (a stored
// window Live does not offer — 90d — snaps to the nearest, 30d).
const LIVE_WINDOWS = [1, 7, 14, 30] as const
type LiveWindow = (typeof LIVE_WINDOWS)[number]

// ── Sort helpers ───────────────────────────────────────────────────────────

type SortField = 'pass_rate' | 'total' | 'failed' | 'started_at' | 'build' | 'suite'
type SortDir   = 'asc' | 'desc'

// The sessions table's header paddings (W40 F-2): the `dense` Table is px-3 py-2; this header was py-2.5 with px-5
// on the edge columns (over the cells' px-5), and a page utility on a `.th` wins (@layer utilities).
const LIVE_TH = 'py-2.5'
const LIVE_TH_EDGE = 'px-5 py-2.5'

function sortSessions(sessions: LiveSessionState[], field: SortField, dir: SortDir) {
  // String sorts (Build, Suite) compare via localeCompare; numeric/date
  // sorts use subtraction. Wrapping in a single sign-flipped multiplier
  // keeps the asc/desc switch trivial.
  const mult = dir === 'asc' ? 1 : -1

  if (field === 'build') {
    // D-88: by the label the Build column renders (the build label, numbers
    // compared as numbers: main-9 before main-10). It sorted by `Run #N`,
    // which the column no longer leads with.
    return [...sessions].sort((a, b) =>
      sessionLabel(a).localeCompare(sessionLabel(b), undefined, { numeric: true }) * mult,
    )
  }

  if (field === 'suite') {
    return [...sessions].sort((a, b) => {
      const av = (a.suite_name || '').trim()
      const bv = (b.suite_name || '').trim()
      // Empty suite names always sink to the bottom regardless of dir
      // so the user can scan named suites first.
      if (!av && bv) return 1
      if (av && !bv) return -1
      return av.localeCompare(bv) * mult
    })
  }

  return [...sessions].sort((a, b) => {
    let va: number
    let vb: number
    if (field === 'started_at') {
      va = a.started_at ? new Date(a.started_at).getTime() : 0
      vb = b.started_at ? new Date(b.started_at).getTime() : 0
    } else {
      va = (a[field] as number) ?? 0
      vb = (b[field] as number) ?? 0
    }
    return (va - vb) * mult
  })
}

// ── SDK language tabs & snippets (components/live/sdkSnippets.ts) ──────────

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  const handleCopy = useCallback(() => {
    void copyTextToClipboard(text).then((ok) => {
      if (!ok) {
        toast.error('Clipboard access denied — copy manually')
        return
      }
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    })
  }, [text])
  return (
    <button
      onClick={handleCopy}
      className="absolute top-2 right-2 p-1 rounded text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:bg-[var(--color-bg-hover)] transition-colors"
      title="Copy to clipboard"
    >
      {copied ? <Check className="h-3.5 w-3.5 text-[var(--status-passed-ink)]" /> : <Copy className="h-3.5 w-3.5" />}
    </button>
  )
}

function CodeBlock({ code }: { code: string }) {
  return (
    <div className="relative group">
      <pre className="bg-[var(--color-bg-card)] rounded p-3 pr-8 text-[var(--color-text-secondary)] overflow-x-auto font-mono leading-relaxed">
        {code}
      </pre>
      <CopyButton text={code} />
    </div>
  )
}

// Direct backend URL — bypasses the Vite proxy which can't stream binary responses.
// Falls back to same-origin so it Just Works behind any ingress (k8s/gcp/aws/k3s).
const SDK_API_BASE =
  (import.meta.env.VITE_API_BASE_URL as string | undefined) ||
  (typeof window !== 'undefined' ? window.location.origin : '')

const SDK_DOWNLOADS: { sdkLang: SDKLang; label: string; backendLang: string }[] = [
  { sdkLang: 'python',     label: 'Python (.zip)',        backendLang: 'python' },
  { sdkLang: 'java',       label: 'Java (.jar)',           backendLang: 'java'   },
  { sdkLang: 'javascript', label: 'JavaScript/TS (.zip)', backendLang: 'js'     },
  { sdkLang: 'go',         label: 'Go (.zip)',             backendLang: 'go'     },
]

function ClientSDKGuide({ projectId }: { projectId?: string }) {
  const [lang, setLang] = useState<SDKLang>('python')
  // W18 DEV-03: the runner within the language (JavaScript and Python have several).
  const [runnerChoice, setRunner] = useState<string | undefined>(undefined)
  const runner = runnerChoice ?? RUNNERS[lang]?.[0]?.id
  const [showSdkDropdown, setShowSdkDropdown] = useState(false)
  const pid = projectId ?? '<project-id>'

  const handleSdkDownload = useCallback((backendLang: string) => {
    // Navigate directly to the backend — Content-Disposition: attachment triggers
    // download without leaving the page, and bypasses the Vite proxy which fails
    // on binary/streaming responses.
    window.location.href = `${SDK_API_BASE}/api/v1/sdk/${backendLang}`
    setShowSdkDropdown(false)
  }, [])

  return (
    <div className="theme-bg-secondary border theme-border rounded-lg p-5">
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2">
          <Terminal className="h-4 w-4 text-[var(--color-text-muted)]" />
          <h3 className="text-sm font-semibold text-[var(--color-text)]">
            Connect a Test Runner
          </h3>
        </div>
        <div className="relative">
          <button
            onClick={() => setShowSdkDropdown(v => !v)}
            className="flex items-center gap-1.5 text-xs text-[var(--color-text-muted)] hover:text-[var(--color-text)] transition-colors"
          >
            <Download className="h-3.5 w-3.5" />
            All client SDKs
            <ChevronDown className="h-3 w-3" />
          </button>
          {showSdkDropdown && (
            <div className="absolute right-0 top-full mt-1 z-10 bg-[var(--color-bg-card)] border theme-border rounded-lg shadow-lg py-1 min-w-[190px]">
              {SDK_DOWNLOADS.map(({ sdkLang, label, backendLang }) => (
                <button
                  key={sdkLang}
                  onClick={() => handleSdkDownload(backendLang)}
                  className="flex items-center gap-2 w-full px-3 py-2 text-xs text-left text-[var(--color-text)] hover:bg-[var(--color-bg-hover)] transition-colors"
                >
                  <Download className="h-3 w-3 text-[var(--color-text-muted)]" />
                  {label}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Language tabs */}
      <div className="flex items-center gap-1 mb-4 bg-[var(--color-bg-card)] rounded-lg p-1 w-fit">
        {SDK_TABS.map((tab) => (
          <button
            key={tab.id}
            onClick={() => { setLang(tab.id); setRunner(undefined) }}
            className={clsx(
              'flex items-center gap-1.5',
              lang === tab.id
                ? 'btn-primary btn-sm'
                : 'px-3 py-1.5 rounded-md text-xs font-medium transition-colors text-[var(--color-text-muted)] hover:text-[var(--color-text)]',
            )}
          >
            <Code2 className="h-3 w-3" />
            {tab.label}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
        <div>
          <p className="text-[var(--color-text-muted)] mb-2 font-medium">1. Install the client SDK</p>
          <CodeBlock code={getInstallSnippet(lang)} />
        </div>
        <div>
          <p className="text-[var(--color-text-muted)] mb-2 font-medium">2. {runnerStepLabel(lang, runner)}</p>
          {RUNNERS[lang] && (
            <div className="flex flex-wrap items-center gap-1 mb-2" role="group" aria-label="Test runner">
              {(RUNNERS[lang] ?? []).map((r) => (
                <button
                  key={r.id}
                  type="button"
                  onClick={() => setRunner(r.id)}
                  aria-pressed={runner === r.id}
                  className={clsx(
                    'px-2 py-0.5 rounded text-xs border',
                    runner === r.id
                      ? 'border-[var(--color-accent)] text-[var(--color-text)]'
                      : 'border-[var(--color-border)] text-[var(--color-text-muted)] hover:text-[var(--color-text)]',
                  )}
                >
                  {r.label}
                </button>
              ))}
            </div>
          )}
          <CodeBlock code={getRunnerSnippet(lang, pid, SDK_API_BASE, runner)} />
        </div>
        <div>
          <p className="text-[var(--color-text-muted)] mb-2 font-medium">
            3. Or use the {lang === 'python' ? 'Python' : lang === 'java' ? 'Java' : lang === 'javascript' ? 'JavaScript' : 'Go'} API directly
          </p>
          <CodeBlock code={getAPISnippet(lang, pid, SDK_API_BASE)} />
        </div>
        <div>
          <p className="text-[var(--color-text-muted)] mb-2 font-medium">4. Stream stats appear here in real-time</p>
          <ul className="space-y-1.5 text-[var(--color-text-muted)] list-disc list-inside">
            <li>Events batched every 100 ms client-side</li>
            <li>Results visible on dashboard within ~1 s</li>
            <li>Final test cases persisted to DB after run completes</li>
          </ul>
        </div>
      </div>
    </div>
  )
}

// ── Main page ──────────────────────────────────────────────────────────────

export default function LiveExecutionPage() {
  const selectedProject = useProjectStore(s => s.activeProject)
  const activeProjectId = useProjectStore(s => s.activeProjectId)
  const isAllProjects = activeProjectId === ALL_PROJECTS_ID
  // In All Projects mode, pass undefined so polling returns all sessions
  const projectId = isAllProjects ? undefined : selectedProject?.id?.toString()
  // The page-local suite filter (usePageSuiteFilter).
  const { selectedSuite, setSelectedSuite, suiteFilter, suiteNames, suiteLabel } = usePageSuiteFilter()
  // Cutoff (in days) for completed sessions shown alongside the always-current
  // active set. 1 = last 24 hours. Sourced from the shared user-level
  // preference (the toolbar's WindowPicker writes it) so selecting "24h" here
  // propagates to Overview/Runs/Trends/Coverage/Summary/My Failures and vice
  // versa. Snapped here too, so the first fetch already uses a window Live offers.
  const storedDays = useTimeWindowStore(s => s.days)
  const days = snapToAllowed(storedDays, LIVE_WINDOWS) as LiveWindow

  const {
    sessions,
    recentEvents: rawRecentEvents,
    wsStatus,
    isLoading,
    loadError,
    mutate,
    // The SETTLED suite scope (250 ms after the last change, VIZ-303): one
    // suite is the scalar `suite_name` it always was, several a repeated
    // `suite_name` — filtered server-side, so the completed-session cap cannot
    // drop matching sessions. The memos below still narrow the WebSocket
    // events, which arrive unfiltered. Flag off: the page-local suite.
  } = useLiveExecution(projectId, suiteFilter, days)
  // W11 GATE-04: the selected project's effective policy bands (one cached
  // read per project; All Projects asks nothing and reads the default bands).
  const passRateBands = useEffectivePassRateBands()

  const [sortField, setSortField] = useState<SortField>('started_at')
  const [sortDir,   setSortDir]   = useState<SortDir>('desc')
  const [search,    setSearch]    = useState('')
  const [filter,    setFilter]    = useState<'all' | 'running' | 'failures'>('all')
  const [feedFilter, setFeedFilter] = useState<'all' | 'errors' | 'runs'>('all')
  const [showRawSessions, setShowRawSessions] = useState(false)
  const { options: suiteOptions } = useSuiteOptions(7)

  // Issue 987: the "Connect a test runner" guide sat collapsed at the bottom
  // while the empty table said only "Start a test run with the client SDK."
  // The empty table now has a button that opens the guide and scrolls to it,
  // and `/live#connect-a-test-runner` (Getting started links there) opens it too.
  const { hash } = useLocation()
  const arrivedForGuide = hash === `#${CONNECT_RUNNER_ID}`
  const [guideOpen, setGuideOpen] = useState(arrivedForGuide)
  const guideRef = useRef<HTMLElement>(null)
  const showGuide = useCallback(() => {
    setGuideOpen(true)
    // After the section has opened, so its steps are on screen and not only its header.
    window.requestAnimationFrame(() => guideRef.current?.scrollIntoView?.({ block: 'start' }))
  }, [])
  useEffect(() => {
    if (arrivedForGuide) guideRef.current?.scrollIntoView?.({ block: 'start' })
  }, [arrivedForGuide])

  const recentEvents = useMemo(() => {
    if (suiteNames.length === 0) return rawRecentEvents
    const matchesAny = (value: string | null | undefined) =>
      suiteNames.some(name => suiteMatchesValue(value, name))
    const visibleRunIds = new Set(
      sessions
        .filter(s => matchesAny(s.suite_name))
        .map(s => s.run_id),
    )
    return rawRecentEvents.filter(event =>
      matchesAny(event.suite_name)
      || (event.run_id ? visibleRunIds.has(event.run_id) : false),
    )
  }, [rawRecentEvents, suiteNames, sessions])

  const suiteScopedSessions = useMemo(() => {
    if (suiteNames.length === 0) return sessions
    return sessions.filter(s => suiteNames.some(name => suiteMatchesValue(s.suite_name, name)))
  }, [sessions, suiteNames])
  // A run is "active" only when it's still emitting telemetry. A run that
  // stops sending events stays as ``status='running'`` in the DB until the
  // 10-min reaper picks it up — those sessions are kept visible (with an
  // "Idle" badge in the table) but excluded from the hero count so the
  // page doesn't claim "5 active runs" when 3 of them are silently stuck.
  // See ``utils/liveSessionFreshness.ts``.
  const suiteScopedRunningSessions = useMemo(
    () => suiteScopedSessions.filter(s => isActivelyRunning(s)),
    [suiteScopedSessions],
  )
  const suiteScopedStaleSessions = useMemo(
    () => suiteScopedSessions.filter(s => isStaleRunning(s)),
    [suiteScopedSessions],
  )

  const handleSort = (field: SortField) => {
    if (field === sortField) {
      setSortDir(d => d === 'asc' ? 'desc' : 'asc')
    } else {
      setSortField(field)
      setSortDir('desc')
    }
  }

  // `ThSort` hands back its `sortKey` as a string; every key it is given is a SortField.
  const onSortKey = (key: string) => handleSort(key as SortField)

  const visibleSessions = useMemo(() => {
    let list = suiteScopedSessions
    // "Running" filter chip matches the hero definition — actually-active
    // sessions only, not stale rows awaiting the reaper.
    if (filter === 'running')  list = list.filter(s => isActivelyRunning(s))
    if (filter === 'failures') list = list.filter(s => (s.failed ?? 0) > 0)
    if (search.trim()) {
      const q = search.toLowerCase()
      list = list.filter(
        s =>
          s.run_id.toLowerCase().includes(q) ||
          s.build_number?.toLowerCase().includes(q) ||
          s.current_test?.toLowerCase().includes(q),
      )
    }
    return sortSessions(list, sortField, sortDir)
  }, [suiteScopedSessions, filter, search, sortField, sortDir])

  // KPIs derived from the currently visible (filtered) sessions. Pass rate uses
  // the canonical passed / (passed + failed + broken) denominator — see
  // computeLiveStats. (Was passed / passed+failed here, dropping BROKEN.)
  const visibleStats = useMemo(() => computeLiveStats(visibleSessions), [visibleSessions])

  // Dedup by ``run_id`` so each LiveSession gets exactly one row in the
  // table. The earlier implementation deduped by ``build_number``, which
  // existed to collapse a legacy ingestion duplicate (one logical run
  // produced two LiveSession rows — slug + UUID — sharing a single
  // build_number). That duplication is gone: the modern SDK creates one
  // LiveSession per run with a server-generated UUID, and parallel
  // TestNG / pytest runs that share a build label (e.g.
  // ``testng-<timestamp>``) are GENUINELY distinct runs that should
  // each get their own row. Incident 2026-05-18: 4 active runs showed
  // ``4 running`` in the hero but only 1 in the table because all four
  // shared the same SDK-supplied build_number.
  //
  // Keeping the dedup function (rather than dropping it entirely) so a
  // future double-emit bug would still collapse identical run_ids
  // instead of rendering ghost rows.
  //
  // D-87 (2026-11-21): keyed by the canonical TestRun id (`sessionKey`:
  // `test_run_id`, else `run_id`). The server lists one run under the SDK's
  // id from Redis / LiveSession rows and under its UUID from the TestRun
  // fallback; keyed by `run_id` alone, a finished LiveStream run showed twice.
  const dedupedSessions = useMemo(() => {
    const byRunId = new Map<string, LiveSessionState>()
    for (const s of visibleSessions) {
      const key = sessionKey(s)
      const existing = byRunId.get(key)
      const ts = s.last_event_at || s.started_at || ''
      const existingTs = existing ? (existing.last_event_at || existing.started_at || '') : ''
      if (!existing || ts > existingTs) byRunId.set(key, s)
    }
    return [...byRunId.values()]
  }, [visibleSessions])

  // Client-side pagination of the sessions table. The KPIs continue to
  // consume visibleSessions in full so their aggregates
  // stay correct; only the on-screen table slices to 25 rows per page.
  const TABLE_PAGE_SIZE = 25
  const [tablePage, setTablePage] = useState(1)
  const sessionsForTable = showRawSessions ? visibleSessions : dedupedSessions
  // Reset to page 1 if the source set (or the raw/deduped toggle) changes,
  // otherwise the user can land on a now-empty page after a filter shift.
  // Reset during render via previous-value tracking rather than a cascading
  // setState-in-effect.
  const sessionsTableKey = `${showRawSessions}|${sessionsForTable.length}`
  const [prevSessionsTableKey, setPrevSessionsTableKey] = useState(sessionsTableKey)
  if (prevSessionsTableKey !== sessionsTableKey) {
    setPrevSessionsTableKey(sessionsTableKey)
    setTablePage(1)
  }
  const tableTotalPages = Math.max(1, Math.ceil(sessionsForTable.length / TABLE_PAGE_SIZE))
  const pagedSessions = useMemo(() => {
    const start = (tablePage - 1) * TABLE_PAGE_SIZE
    return sessionsForTable.slice(start, start + TABLE_PAGE_SIZE)
  }, [sessionsForTable, tablePage])

  // Last update timestamp for the header.
  const lastUpdateLabel = recentEvents[0]
    ? formatClock(recentEvents[0].timestamp)
    : '—'

  // Pipeline events feed. Maps recentEvents through a small tone-aware
  // mapper so the success/info/warning/error palette surfaces correctly.
  // Filter tabs trim by tone (errors) or to run start/complete (runs).
  type FeedEvent = {
    label: string
    time: string
    ago: string
    kind: string
    /** D-90: the second line in words (a result's status and build, or what the event is); never the raw frame type. */
    sub: string
    tone: 'success' | 'info' | 'warning' | 'error'
    detail?: string
    runId?: string
  }
  const pipelineEvents: FeedEvent[] = useMemo(() => {
    return recentEvents.map(e => {
      // W25e: the server listed fewer results than it folded into one frame —
      // an info row saying how many (so it is never under "Errors").
      const omitted = e.type === LIVE_RESULTS_OMITTED
      const tone: FeedEvent['tone'] =
        omitted ? 'info' :
        e.type === 'live_warning' ? 'warning' :
        e.type === 'live_run_complete' ? 'success' :
        e.last_status?.toUpperCase() === 'FAILED' || e.last_status?.toUpperCase() === 'BROKEN' ? 'error' :
        e.type === 'live_test_result' ? 'success' :
        'info'
      // What the event IS. These used to be the names of the four invented
      // "workflow" stages (Stream Connection, Run Monitoring, …).
      // D-90 (2026-11-21): a test result is titled by the test it reports
      // (every card read "Test result"), and any other frame type is named in
      // words rather than falling to "Stream event" with its raw type.
      const isResult = e.type === 'live_test_result'
      const label =
        omitted ? 'More results' :
        e.type === 'live_run_complete' ? 'Run completed' :
        e.type === 'live_run_started' ? 'Run started' :
        isResult ? (e.last_test || 'Test result') :
        e.type === 'live_warning' ? 'Warning' :
        eventTypeWords(e.type)
      // The second line: the result's status, then the build it belongs to.
      const build = e.build_number ? runBuildLabel({ build_number: e.build_number }) : undefined
      const sub = [
        isResult ? (statusWords(e.last_status) ?? 'Result') : undefined,
        build,
      ].filter(Boolean).join(' · ')
      // A warning the server folded N times inside one frame says so once.
      const repeated = e.type === 'live_warning' && (e.coalesced ?? 0) > 1 && e.message
      return {
        label,
        time: formatClock(e.timestamp),
        ago: relativeTime(e.timestamp),
        kind: e.type,
        sub,
        tone,
        detail: repeated ? `${e.message} (${e.coalesced} times)` : e.message,
        runId: e.run_id,
      }
    })
  }, [recentEvents])
  const filteredFeed = useMemo(() => {
    if (feedFilter === 'errors') return pipelineEvents.filter(e => e.tone === 'error' || e.tone === 'warning')
    if (feedFilter === 'runs') return pipelineEvents.filter(e => e.kind.startsWith('live_run_') || e.kind === 'rollup_finalized')
    return pipelineEvents
  }, [pipelineEvents, feedFilter])

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <LoadingSpinner size="lg" />
      </div>
    )
  }

  // Anchor everything on whether anything is happening RIGHT NOW. Drives the
  // hero-state copy in the status strip and the LIVE badge animation.
  const liveSummary = (() => {
    const idleCount = suiteScopedStaleSessions.length
    const idleSuffix = idleCount > 0
      ? ` · ${idleCount} idle waiting on reaper`
      : ''
    if (suiteScopedRunningSessions.length > 0) {
      // D-89 (2026-11-21): "tests in flight" was the sum of the totals the
      // running sessions declared, finished tests included. It now counts
      // the tests those sessions have declared and not reported yet.
      const stillToRun = testsStillToRun(suiteScopedRunningSessions)
      return {
        hero: `${suiteScopedRunningSessions.length} active run${suiteScopedRunningSessions.length > 1 ? 's' : ''}`,
        sub: `${formatNumber(stillToRun)} test${stillToRun === 1 ? '' : 's'} still to run${idleSuffix}`,
        isLive: true,
      }
    }
    if (suiteScopedSessions.length > 0) {
      const last = suiteScopedSessions.find(s => s.completed_at) ?? suiteScopedSessions[0]
      const lastTs = last?.completed_at || last?.last_event_at
      const ago = lastTs ? relativeTime(new Date(lastTs).getTime()) : '—'
      return {
        hero: 'No active runs',
        sub: `Last completed ${ago}${idleSuffix}`,
        isLive: false,
      }
    }
    return { hero: 'No active runs', sub: 'Stream is connected — waiting for the first run', isLive: false }
  })()

  // The old title row's chips (project, suite) as the compact header's one line.
  const subtitle = [
    `Real-time test execution stream — ${selectedProject ? selectedProject.name : 'all projects'}`,
    suiteLabel ? `Suite ${suiteLabel}` : null,
  ].filter(Boolean).join(' · ')

  const scopeControls = (
    <>
      {/* The window bounds the COMPLETED sessions; active runs always show. */}
      <span title="Completed sessions window — active runs always show" className="inline-flex">
        <WindowPicker options={LIVE_WINDOWS} />
      </span>
      <SuiteFilterSelect
        value={selectedSuite}
        onChange={setSelectedSuite}
        options={suiteOptions}
        allLabel="All suites"
      />
    </>
  )

  // The totals, the table and the feed are claims about the sessions: none is made before they were read.
  if (loadError) {
    return (
      <PageShell className="space-y-4">
        <PageHeader
          compact
          title="Live"
          subtitle={subtitle}
          helpTopic={HELP_TOPIC}
          actions={<div data-page-toolbar="" className="flex flex-wrap items-center gap-3 text-xs">{scopeControls}</div>}
        />
        <DataUnavailable error={loadError} onRetry={() => void mutate()} testId="live-unavailable" />
      </PageShell>
    )
  }

  return (
    <PageShell className="space-y-4">
      {/* ════ Header ════ */}
      <PageHeader
        compact
        title="Live"
        subtitle={subtitle}
        helpTopic={HELP_TOPIC}
        actions={
          <div data-page-toolbar="" className="flex flex-wrap items-center gap-3 text-xs text-[var(--color-text-muted)]">
            {scopeControls}
            {/* Pulses while a run is actively streaming (the hero's "active" definition). */}
            <span
              data-live-badge={liveSummary.isLive ? 'live' : 'idle'}
              className={clsx(
                'inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full text-2xs font-medium border',
                liveSummary.isLive
                  ? 'bg-[var(--status-passed-bg)] text-[var(--status-passed-ink)] border-[var(--status-passed-bd)]'
                  : 'bg-[var(--color-bg-card)] text-[var(--color-text-muted)] border-[var(--color-border)]',
              )}
            >
              <span className={clsx(
                'h-2 w-2 rounded-full',
                liveSummary.isLive ? 'bg-[var(--status-passed)] animate-pulse' : 'bg-[var(--color-text-faint)]',
              )} />
              LIVE
            </span>
            <span className="flex items-center gap-1.5">
              <RefreshCw className="w-3 h-3" />
              Auto-refresh on
            </span>
            <span className="text-[var(--color-text-faint)]">·</span>
            <span>
              Last update <span className="font-mono text-[var(--color-text-secondary)]">{lastUpdateLabel}</span>
            </span>
            <WsStatusBadge status={wsStatus} />
          </div>
        }
      />

      {/* ════ Status strip (replaces 4 KPI tiles) ════ */}
      <section className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-bg-secondary)] p-5">
        <div className="flex flex-wrap items-center gap-x-10 gap-y-4">
          {/* Hero state */}
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-lg bg-[var(--color-bg-hover)] flex items-center justify-center">
              {liveSummary.isLive
                ? <Activity className="w-4 h-4 text-[var(--status-passed-ink)]" />
                : <Pause className="w-4 h-4 text-[var(--color-text-muted)]" />}
            </div>
            <div>
              <p className="eyebrow uppercase text-[var(--color-text-muted)]">Current</p>
              <p className="text-sm font-semibold text-[var(--color-text)]">{liveSummary.hero}</p>
              <p className="text-2xs text-[var(--color-text-muted)] mt-0.5">{liveSummary.sub}</p>
            </div>
          </div>
          <div className="hidden sm:block w-px h-12 bg-[var(--color-border)]" />
          {/* Inline KPIs */}
          <div className="flex items-baseline gap-1">
            <p className="text-2xl font-semibold tabular-nums text-[var(--color-text)]">{formatNumber(visibleStats.totalTests)}</p>
            {/* D-89: these figures cover every session listed, finished ones
                included, so the strip names the window they come from. */}
            <p data-live-strip-scope="" className="text-2xs text-[var(--color-text-muted)] ml-1.5 leading-tight">
              tests across {dedupedSessions.length} run{dedupedSessions.length === 1 ? '' : 's'}<br />
              in {windowPhrase(days)}
            </p>
          </div>
          <div>
            <p className="eyebrow uppercase text-[var(--color-text-muted)]">Pass rate</p>
            <div className="flex items-center gap-2 mt-0.5">
              <p className={clsx('text-2xl font-semibold tabular-nums', passRateColor(visibleStats.overallPassRate, passRateBands))}>
                {visibleStats.overallPassRate}%
              </p>
              {visibleStats.totalTests > 0 && (
                <PassRateChip rate={visibleStats.overallPassRate} bands={passRateBands} />
              )}
            </div>
          </div>
          {/* Pass/fail bar */}
          <div className="flex-1 min-w-[240px]">
            <div className="flex items-center justify-between text-2xs text-[var(--color-text-muted)] mb-1.5">
              <span>
                {visibleStats.totalPassed} passed
                {visibleStats.totalFailed > 0 && (
                  <> · <span className="text-[var(--status-failed-ink)]">{visibleStats.totalFailed} failed</span></>
                )}
                {visibleStats.totalBroken > 0 && (
                  <> · <span className="text-[var(--status-broken-ink)]">{visibleStats.totalBroken} broken</span></>
                )}
                {visibleStats.totalSkipped > 0 && <> · {visibleStats.totalSkipped} skipped</>}
              </span>
              <span className="font-mono">{visibleStats.totalTests} total</span>
            </div>
            <div className="bg-[var(--color-bg-hover)] rounded-full h-1.5 overflow-hidden flex">
              {visibleStats.totalTests > 0 ? (
                <>
                  <span className="bg-[var(--status-passed)] h-full" style={{ width: `${(visibleStats.totalPassed / visibleStats.totalTests) * 100}%` }} />
                  <span className="bg-[var(--status-failed)] h-full" style={{ width: `${(visibleStats.totalFailed / visibleStats.totalTests) * 100}%` }} />
                  <span className="bg-[var(--status-broken)] h-full" style={{ width: `${(visibleStats.totalBroken / visibleStats.totalTests) * 100}%` }} />
                </>
              ) : null}
            </div>
          </div>
        </div>
      </section>

      {/* ════ Sessions table (deduped) ════ */}
      <section className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-bg-secondary)] overflow-hidden">
        <div className="flex items-center gap-3 px-5 py-4 border-b border-[var(--color-border)] flex-wrap">
          {/* Issue 991: a row is one run (deduped by the run's id below), so the table says runs, as its search box does. */}
          <h2 className="text-sm font-semibold text-[var(--color-text)] flex-1">Runs</h2>
          <div className="flex items-center gap-1 bg-[var(--color-bg-card)] rounded-md p-0.5">
            {(['all', 'running', 'failures'] as const).map(f => {
              const count =
                f === 'all' ? suiteScopedSessions.length :
                // Match the hero's "active" definition so the chip badge
                // doesn't disagree with the headline KPI.
                f === 'running' ? suiteScopedSessions.filter(s => isActivelyRunning(s)).length :
                suiteScopedSessions.filter(s => (s.failed ?? 0) > 0).length
              return (
                <button
                  key={f}
                  type="button"
                  onClick={() => setFilter(f)}
                  className={clsx(
                    'px-2.5 py-1 rounded text-xs font-medium',
                    filter === f
                      ? 'bg-[var(--color-bg-hover)] text-[var(--color-text)]'
                      : 'text-[var(--color-text-muted)] hover:text-[var(--color-text)]',
                  )}
                >
                  {f === 'failures' ? 'Has failures' : f.charAt(0).toUpperCase() + f.slice(1)}
                  <span className="ml-1 text-[var(--color-text-muted)]">{count}</span>
                </button>
              )
            })}
          </div>
          <div className="relative">
            <Search className="w-3.5 h-3.5 absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--color-text-faint)]" />
            <input
              type="text"
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder="Search runs…"
              className="bg-[var(--color-bg-card)] border border-[var(--color-border)] rounded pl-8 pr-2 py-1 text-xs w-44 text-[var(--color-text)] placeholder-[var(--color-text-faint)] focus:outline-none focus:border-[var(--color-accent)]"
            />
          </div>
        </div>
        <div className="overflow-x-auto">
          {/* W40 F-2: the ONE table (`.th` labels on the sunken row; `ThSort` = a real button + aria-sort). The header
              keeps the paddings it already used (`LIVE_TH` / `LIVE_TH_EDGE`), so no row grows and the edge labels
              stay over the cells' px-5. */}
          <Table density="dense" className="text-xs">
            <thead>
              <tr className="border-b border-[var(--color-border)]">
                <ThSort label="Build" sortKey="build" currentKey={sortField} dir={sortDir} onSort={onSortKey} className={LIVE_TH_EDGE} />
                <ThSort label="Suite" sortKey="suite" currentKey={sortField} dir={sortDir} onSort={onSortKey} className={LIVE_TH} />
                <Th className={LIVE_TH}>Status</Th>
                <ThSort label="Tests" sortKey="total" currentKey={sortField} dir={sortDir} onSort={onSortKey} numeric className={LIVE_TH} />
                <Th numeric className={LIVE_TH}>Pass</Th>
                <ThSort label="Failed" sortKey="failed" currentKey={sortField} dir={sortDir} onSort={onSortKey} numeric className={LIVE_TH} />
                <Th className={LIVE_TH} style={{ width: 140 }}>Outcome</Th>
                <Th className={LIVE_TH}>Release</Th>
                <ThSort
                  label="Timing" sortKey="started_at" currentKey={sortField} dir={sortDir} onSort={onSortKey}
                  align="right" className={LIVE_TH_EDGE}
                />
              </tr>
            </thead>
            <tbody>
              {(showRawSessions ? visibleSessions : dedupedSessions).length === 0 && (
                <tr>
                  <td colSpan={9} className="px-5 py-10 text-center text-[var(--color-text-muted)]">
                    {suiteScopedSessions.length === 0 ? (
                      // D-94: the table lists finished sessions too, so "no active" was wrong.
                      // Issue 987: the way to a first session is the guide below, so the empty table opens it.
                      <div className="flex flex-col items-center gap-2" data-testid="live-empty">
                        <span>{`No runs in ${windowPhrase(days)}. A run appears here while a test runner sends it.`}</span>
                        <button type="button" onClick={showGuide} className="btn-secondary btn-sm inline-flex items-center gap-1.5">
                          <Terminal className="h-3.5 w-3.5" /> Connect a test runner
                        </button>
                        <span className="text-2xs">
                          The runner's reporter needs a project key. An administrator creates one under Admin → Project → Streaming API keys.
                        </span>
                      </div>
                    ) : 'No runs match the current filter.'}
                  </td>
                </tr>
              )}
              {pagedSessions.map(s => {
                const passW = s.total > 0 ? (s.passed / s.total) * 100 : 0
                const failW = s.total > 0 ? (s.failed / s.total) * 100 : 0
                return (
                  <tr key={sessionKey(s)} className="border-b border-[var(--color-border)] hover:bg-[color-mix(in srgb, var(--color-accent) 4%, transparent)] last:border-b-0">
                    <td className="px-5 py-3">
                      <div className="flex items-center gap-2">
                        <span className={clsx('h-2 w-2 rounded-full flex-shrink-0', statusDot(s.status))} />
                        <div>
                          {/* D-86: link by the canonical TestRun id. SDK run ids
                              are often slugs (`ci-build-42`) that /runs/{id}
                              refuses, so a row that does not know its TestRun
                              id yet shows its label as text, not a dead link.
                              D-88: the label is the build label (shared
                              helper), not `Run #N`, which read "Run #1" while
                              a run streamed. */}
                          {(() => {
                            const pageId = sessionRunPageId(s)
                            const label = sessionLabel(s)
                            return pageId ? (
                              <Link
                                to={`/runs/${pageId}`}
                                className="font-mono text-[var(--color-text)] hover:text-[var(--color-accent-ink)]"
                              >
                                {label}
                              </Link>
                            ) : (
                              <span
                                className="font-mono text-[var(--color-text)]"
                                title="The run page opens once the server has saved this run"
                              >
                                {label}
                              </span>
                            )
                          })()}
                          {/* The muted line: the per-suite ordinal for a finished
                              run, then when the run started, so two rows with the
                              same build label are told apart. */}
                          <div className="font-mono text-2xs text-[var(--color-text-faint)]">
                            {[sessionOrdinal(s), formatRunWhen(s.started_at)].filter(Boolean).join(' · ') || '—'}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td className="px-3 py-3">
                      <SuiteBadge
                        primary={(s as unknown as { suite_name?: string | null }).suite_name}
                        all={null}
                        linkTo={name => `/test-management?tab=Test+Suites&suite=${encodeURIComponent(name)}`}
                      />
                    </td>
                    <td className="px-3 py-3">
                      {(() => {
                        // A ``running`` row that hasn't emitted in ~60s is
                        // probably dead-and-waiting-for-the-reaper. Surface
                        // that explicitly so the user doesn't think it's
                        // still in flight.
                        const stale = isStaleRunning(s)
                        return (
                          <span className={clsx(
                            'inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-2xs font-medium border',
                            stale
                              ? 'bg-[var(--status-broken-bg)] text-[var(--status-broken-ink)] border-[var(--status-broken-bd)]'
                              : s.status === 'running'
                                ? 'bg-[color-mix(in srgb, var(--color-accent) 10%, transparent)] text-[var(--color-accent-ink)] border-[color-mix(in srgb, var(--color-accent) 30%, transparent)]'
                                : 'bg-[color-mix(in srgb, var(--status-passed) 10%, transparent)] text-[var(--status-passed-ink)] border-[color-mix(in srgb, var(--status-passed) 30%, transparent)]',
                          )}
                          title={stale ? 'No telemetry for over a minute — pending reaper cleanup' : undefined}
                          >
                            {stale ? 'idle' : s.status}
                          </span>
                        )
                      })()}
                    </td>
                    <td className="px-3 py-3 text-right tabular-nums text-[var(--color-text)]">
                      {s.total}
                      {s.status === 'running' && s.planned_tests != null && (
                        <span className="block text-2xs text-[var(--color-text-muted)]"> of {s.planned_tests} planned</span>
                      )}
                    </td>
                    <td className="px-3 py-3 text-right tabular-nums text-[var(--color-text)]">{s.passed}</td>
                    <td className="px-3 py-3 text-right tabular-nums text-[var(--status-failed-ink)] font-medium">
                      {s.failed > 0 ? s.failed : <span className="text-[var(--color-text-faint)]">0</span>}
                    </td>
                    <td className="px-3 py-3">
                      <div className="flex items-center gap-2">
                        <div className="bg-[var(--color-bg-hover)] rounded-full h-1.5 overflow-hidden flex w-24">
                          <span className="bg-[var(--status-passed)] h-full" style={{ width: `${passW}%` }} />
                          <span className="bg-[var(--status-failed)] h-full" style={{ width: `${failW}%` }} />
                        </div>
                        {/* No rate until a test has passed or failed: it read
                            "0.0%" for a run at 10 passed, 1 failed (browser E2E pass). */}
                        {s.pass_rate == null ? (
                          <span className="font-medium text-[var(--color-text-faint)]" title="No pass rate: no test has passed or failed yet">—</span>
                        ) : (
                          <span className={clsx('font-medium tabular-nums', passRateColor(s.pass_rate, passRateBands))}>
                            {s.pass_rate.toFixed(1)}%
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="px-3 py-3">
                      {s.release_name ? (
                        <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-2xs font-medium border bg-[var(--status-flaky-bg)]/30 text-[var(--status-flaky-ink)] border-[var(--status-flaky-bd)]/30">
                          <Package className="w-2.5 h-2.5" />
                          {s.release_name}
                        </span>
                      ) : (
                        <span className="text-[var(--color-text-faint)]">—</span>
                      )}
                    </td>
                    {/* Timing — Started/End merged. When the session has not
                        closed, `end` carries last_event_at under `live`, so the
                        "still running, last seen" hint survives the merge. */}
                    <TimingCell
                      started={s.started_at}
                      end={s.completed_at ?? s.last_event_at}
                      live={!s.completed_at}
                      className="px-5 py-3 font-mono text-2xs"
                    />
                  </tr>
                )
              })}
            </tbody>
          </Table>
        </div>
        <Pagination
          page={tablePage}
          pages={tableTotalPages}
          total={sessionsForTable.length}
          onChange={setTablePage}
        />
        <div className="px-5 py-2.5 border-t border-[var(--color-border)] text-2xs text-[var(--color-text-muted)] flex items-center justify-between flex-wrap gap-2">
          <span>
            {dedupedSessions.length} session{dedupedSessions.length === 1 ? '' : 's'}
            {visibleSessions.length > dedupedSessions.length && (
              // Reach this branch only if a future double-emit produces
              // two LiveSession rows with the SAME ``run_id`` — at which
              // point telling the user "duplicate run_id collapsed" is
              // the right copy. The legacy slug-vs-UUID pattern is gone
              // (the dedup is now keyed by run_id; see comment at
              // ``dedupedSessions`` above).
              <> · {visibleSessions.length - dedupedSessions.length} duplicate run_id row{visibleSessions.length - dedupedSessions.length === 1 ? '' : 's'} collapsed</>
            )}
          </span>
          {visibleSessions.length > dedupedSessions.length && (
            <button
              type="button"
              onClick={() => setShowRawSessions(v => !v)}
              className="text-[var(--color-accent-ink)] hover:underline flex items-center gap-1"
            >
              <List className="w-3 h-3" />
              {showRawSessions ? 'Hide raw rows' : `Show ${visibleSessions.length} raw rows`}
            </button>
          )}
        </div>
      </section>

      {/* ════ Event feed ════ */}
      {/* Full width now that the decorative workflow panel beside it is gone;
          capped so a 200-event buffer scrolls inside the panel. */}
      <aside
        aria-label="Run events"
        className="rounded-2xl border border-[var(--color-border)] bg-[var(--color-bg-secondary)] flex flex-col max-h-[480px]"
      >
        <div className="flex items-center justify-between gap-2 px-4 py-3 border-b border-[var(--color-border)]">
          <div className="flex items-center gap-2">
            <p className="text-sm font-semibold text-[var(--color-text)]">Run events</p>
            <span className="inline-flex items-center px-2 py-0.5 rounded-full text-2xs font-medium border bg-[var(--color-bg-hover)] text-[var(--color-text-muted)] border-[var(--color-border)]">
              {pipelineEvents.length}
            </span>
          </div>
          <div className="flex gap-1">
            {(['all', 'errors', 'runs'] as const).map(f => (
              <button
                key={f}
                type="button"
                onClick={() => setFeedFilter(f)}
                className={clsx(
                  'px-2 py-0.5 rounded eyebrow uppercase',
                  feedFilter === f
                    ? 'bg-[var(--color-bg-hover)] text-[var(--color-text)]'
                    : 'text-[var(--color-text-muted)] hover:text-[var(--color-text)]',
                )}
              >
                {f}
              </button>
            ))}
          </div>
        </div>
        <div className="flex-1 overflow-y-auto px-3 py-2 space-y-1.5">
          {filteredFeed.length === 0 ? (
            <div className="flex flex-col items-center justify-center h-40 text-[var(--color-text-faint)]">
              <Radio className="h-7 w-7 mb-2 opacity-40" />
              <p className="text-xs">Waiting for events…</p>
            </div>
          ) : (
            filteredFeed.map((e, i) => {
              const Icon = e.tone === 'success' ? CheckCircle2 : e.tone === 'warning' ? AlertTriangle : e.tone === 'error' ? XCircle : CircleDot
              const iconColor =
                e.tone === 'success' ? 'text-[var(--status-passed-ink)]' :
                e.tone === 'warning' ? 'text-[var(--status-broken-ink)]' :
                e.tone === 'error' ? 'text-[var(--status-failed-ink)]' :
                'text-[var(--color-accent-ink)]'
              return (
                <div
                  key={`${e.kind}-${e.time}-${i}`}
                  className="rounded-lg border border-[var(--color-border)] bg-[var(--color-bg-card)]/60 px-3 py-2 hover:border-[var(--color-border-light)]"
                >
                  <div className="flex items-start gap-2">
                    <Icon className={clsx('w-3.5 h-3.5 mt-0.5 flex-shrink-0', iconColor)} />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <p className="text-xs font-medium text-[var(--color-text)] truncate">{e.label}</p>
                        {/* relativeTime already says "… ago" / "just now". */}
                        <span className="text-2xs text-[var(--color-text-faint)] font-mono whitespace-nowrap">
                          {e.ago}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 mt-0.5">
                        {e.sub && <span data-feed-sub="" className="text-2xs text-[var(--color-text-muted)]">{e.sub}</span>}
                        {e.detail && <span className="text-2xs text-[var(--color-text-muted)] truncate">· {e.detail}</span>}
                      </div>
                    </div>
                  </div>
                </div>
              )
            })
          )}
        </div>
        <div className="px-4 py-2 border-t border-[var(--color-border)] text-2xs text-[var(--color-text-muted)] flex items-center justify-between">
          <span>{`Streaming · ${LIVE_FRAME_INTERVAL_MS} ms batches`}</span>
          <span className="font-mono">{recentEvents.length} buffered</span>
        </div>
      </aside>

      {/* ════ Connect a runner (collapsed) ════ */}
      <section
        id={CONNECT_RUNNER_ID}
        ref={guideRef}
        className="scroll-mt-4 rounded-2xl border border-[var(--color-border)] bg-[var(--color-bg-secondary)]"
      >
        <details open={guideOpen} onToggle={(event) => setGuideOpen(event.currentTarget.open)}>
          <summary className="cursor-pointer px-5 py-4 flex items-center gap-3 list-none [&::-webkit-details-marker]:hidden">
            <div className="w-9 h-9 rounded-lg bg-[var(--color-bg-hover)] flex items-center justify-center">
              <Terminal className="w-4 h-4 text-[var(--color-text-muted)]" />
            </div>
            <div className="flex-1">
              <p className="text-sm font-semibold text-[var(--color-text)]">Connect a test runner</p>
              <p className="text-2xs text-[var(--color-text-muted)] mt-0.5">
                Stream pytest, Robot, JUnit, TestNG, Jest, Mocha, Playwright, Vitest, Cypress, Cucumber or Go test events into this dashboard
              </p>
            </div>
            <span className="text-2xs text-[var(--color-text-muted)] mr-2">Python · Java · JS · Go SDKs</span>
            <ChevronDown className="w-4 h-4 text-[var(--color-text-muted)] transition-transform [details[open]_&]:rotate-180" />
          </summary>
          <div className="px-5 py-4 border-t border-[var(--color-border)]">
            <p className="mb-4 text-xs text-[var(--color-text-muted)]" data-testid="live-guide-key">
              The reporter needs a project key, not a personal key. An administrator creates one under Admin → Project →
              Streaming API keys, with the project selected.
            </p>
            <ClientSDKGuide projectId={selectedProject?.id} />
          </div>
        </details>
      </section>
    </PageShell>
  )
}
