/**
 * Issue 991: one word for one thing, read from the sources.
 *
 * Four words meant several things on screen. "Promote" was a cluster filed as a defect, the end of a quarantine
 * and an automated test made a managed case; "Release" was a software release and the end of a quarantine; "Hold"
 * was a No-Go decision and a retention hold; "Pipeline" was the analysis, the CI, the Live page's event feed and
 * the Runs page's health. And six labels started an analysis.
 *
 * The fixed words:
 *  - **End quarantine** takes a test out of quarantine (never "Promote out", never "Release");
 *  - **Legal hold** is the hold that stops a purge or a deletion (never a bare "Hold" / "On hold");
 *  - **Analyse** starts the standard analysis and **Deep analyse** starts a deep investigation: two verbs;
 *  - a count of runs says **runs** (a build is the CI's build number; two runs can carry the same one), and the
 *    Live page lists runs and their **Run events**.
 *
 * This test reads every production source and the in-app guide and fails on a retired label in text a user can
 * read. Comments are not read. `PENDING` lists the uses that are known and not yet changed, each with the
 * number of lines that carry it and the reason; a use that is not listed fails, and so does a listed use that
 * is gone (the entry then has to be deleted), so the list cannot hide anything.
 */
import { describe, expect, it } from 'vitest'

const CODE = import.meta.glob('/src/**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>
const GUIDE = import.meta.glob('/src/content/guide/*.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>

const production: Record<string, string> = {
  ...Object.fromEntries(
    Object.entries(CODE).filter(([path]) => !/\.test\.tsx?$/.test(path) && !path.startsWith('/src/test/') && !path.startsWith('/src/pages/dev/')),
  ),
  ...GUIDE,
}

interface Retired {
  id: string
  /** The retired label, as it would be written on screen. */
  pattern: RegExp
  use: string
}

const RETIRED: readonly Retired[] = [
  { id: 'quarantine-promote', pattern: /Promote out|Promoted out of quarantine|[Rr]eady to promote/, use: 'End quarantine' },
  {
    id: 'quarantine-release',
    pattern: /Release automatically after|Release after this many|Confirm release|Quarantine released|released from quarantine|quarantine is released/,
    use: 'End quarantine',
  },
  { id: 'hold', pattern: /\bRetention holds?\b|\bPlace hold\b|\bOn hold\b|Hold this compliance pack|\bHold (?:placed|released)\b/, use: 'Legal hold' },
  { id: 'analyse', pattern: /Trigger pipeline|Re-analy[sz]e|Analyze failures/, use: 'Analyse' },
  { id: 'deep-analyse', pattern: /Run Deep Analysis|Run deep investigation/, use: 'Deep analyse' },
  { id: 'runs-not-builds', pattern: /\bbuilds? in window\b|\bbuilds (?:failed|passing)\b|\bbuilds?, (?:\d+ )?with failures/, use: 'runs' },
  { id: 'live-runs', pattern: /Pipeline events|No sessions (?:in|match)\b/, use: 'Run events / runs' },
]

interface Pending {
  path: string
  id: string
  lines: number
  why: string
}

/**
 * Known uses that are not changed yet. Reviewed for issue 991; each is to be removed with its entry.
 * The run page's header is being regrouped under issue 995, so its labels were left to that change: the wanted
 * ones are "Analyse" (for "Trigger pipeline") and "Deep analyse" (for "Deep investigation"), and every sentence
 * below names that header item as it reads today.
 */
const PENDING: readonly Pending[] = [
  { path: '/src/pages/RunDetailPage.tsx', id: 'analyse', lines: 1, why: 'the run header\'s Analyse menu item (issue 995 owns the header)' },
  { path: '/src/pages/run/RunEvidenceTab.tsx', id: 'analyse', lines: 1, why: 'names the run header\'s menu item' },
  { path: '/src/content/guide/runs.md', id: 'analyse', lines: 4, why: 'names the run header\'s menu item' },
  { path: '/src/content/guide/ai-agents.md', id: 'analyse', lines: 4, why: 'names the run header\'s menu item' },
  { path: '/src/content/guide/workflows.md', id: 'analyse', lines: 2, why: 'names the run header\'s menu item' },
  { path: '/src/pages/ReleaseGatePage.tsx', id: 'deep-analyse', lines: 1, why: 'a link to the run\'s Analysis tab on the Run gate page (issue 992 owns the page)' },
  { path: '/src/pages/RunsPage.tsx', id: 'deep-analyse', lines: 1, why: 'the hover text of "Bulk deep"; the bulk bar\'s two buttons are to be renamed together' },
  { path: '/src/components/release/overridePrerequisite.ts', id: 'deep-analyse', lines: 1, why: 'the sentence shown when there is no stored decision to override' },
  { path: '/src/content/guide/troubleshooting.md', id: 'deep-analyse', lines: 1, why: 'names the Run gate page\'s link, which is listed above' },
]

/** The text with comments blanked, line for line, so a line number still points at the source. */
export function withoutComments(path: string, text: string): string {
  if (path.endsWith('.md')) return text
  const blank = (match: string) => match.replace(/[^\n]/g, ' ')
  return text
    .replace(/\/\*[\s\S]*?\*\//g, blank)
    .split('\n')
    .map((line) => {
      // A line comment: `//` at the start, or after code and a space. `://` (an address) is not one.
      const at = line.search(/(^|\s)\/\/(?!\/?\w+\.\w)/)
      return at === -1 ? line : line.slice(0, at)
    })
    .join('\n')
}

interface Finding {
  path: string
  line: number
  id: string
  text: string
}

function scan(sources: Record<string, string>, retired: readonly Retired[] = RETIRED): Finding[] {
  const out: Finding[] = []
  for (const [path, raw] of Object.entries(sources)) {
    withoutComments(path, raw).split('\n').forEach((text, i) => {
      for (const word of retired) {
        if (word.pattern.test(text)) out.push({ path, line: i + 1, id: word.id, text: text.trim().slice(0, 120) })
      }
    })
  }
  return out
}

/** What the scan found against what is listed: every difference, in words. */
function judge(findings: readonly Finding[], pending: readonly Pending[] = PENDING): string[] {
  const problems: string[] = []
  const counts = new Map<string, Finding[]>()
  for (const f of findings) counts.set(`${f.path}|${f.id}`, [...(counts.get(`${f.path}|${f.id}`) ?? []), f])
  const listed = new Map(pending.map((p) => [`${p.path}|${p.id}`, p]))
  for (const [key, found] of counts) {
    const entry = listed.get(key)
    const use = RETIRED.find((r) => r.id === found[0].id)?.use ?? '?'
    if (!entry) {
      for (const f of found) problems.push(`${f.path}:${f.line} uses a retired label (say "${use}"): ${f.text}`)
    } else if (found.length !== entry.lines) {
      problems.push(`${entry.path} has ${found.length} line(s) with the retired "${entry.id}" label, the list says ${entry.lines}: lines ${found.map((f) => f.line).join(', ')}`)
    }
  }
  for (const [key, entry] of listed) {
    if (!counts.has(key)) problems.push(`${entry.path} no longer uses the retired "${entry.id}" label: delete its entry from PENDING`)
  }
  return problems
}

describe('fixed words in the sources (issue 991)', () => {
  it('the scan reads the app and the guide (positive control)', () => {
    expect(Object.keys(production).length).toBeGreaterThan(400)
    expect(Object.keys(GUIDE).length).toBeGreaterThan(15)
    // The new words are on screen where the old ones were.
    expect(production['/src/pages/QuarantinePage.tsx']).toContain('End quarantine')
    expect(production['/src/components/retention/HoldsCard.tsx']).toContain('Legal holds')
    expect(production['/src/pages/DeepInvestigationPage.tsx']).toContain('Deep analyse')
    expect(production['/src/pages/AgentStatusPage.tsx']).toMatch(/\n\s+Analyse\n/)
    expect(production['/src/pages/LiveExecutionPage.tsx']).toContain('Run events')
  })

  it('no retired label is written where a user reads it, beyond the listed ones', () => {
    expect(judge(scan(production))).toEqual([])
  })

  it('the list of known uses is short, and every entry says why', () => {
    expect(PENDING.length).toBeLessThanOrEqual(10)
    for (const entry of PENDING) {
      expect(entry.why.length, entry.path).toBeGreaterThan(20)
      expect(RETIRED.some((r) => r.id === entry.id), entry.id).toBe(true)
      expect(entry.path in production, entry.path).toBe(true)
    }
  })

  it('each rule matches the label it retires and not the word that replaces it (positive control)', () => {
    const cases: [string, string, string][] = [
      ['quarantine-promote', '<ArrowUpCircle /> Promote out', '<ArrowUpCircle /> End quarantine now'],
      ['quarantine-promote', 'Ready to promote', 'Ready to end quarantine'],
      ['quarantine-release', 'aria-label="Release automatically after the consecutive passes below"', 'aria-label="End quarantine automatically after the consecutive passes below"'],
      ['quarantine-release', "success: 'Quarantine released'", "success: 'Quarantine ended'"],
      ['hold', 'Retention holds', 'Legal holds'],
      ['hold', '>Place hold</button>', '>Place legal hold</button>'],
      ['hold', "ON_HOLD_LABEL = 'On hold'", "ON_HOLD_LABEL = 'On legal hold'"],
      ['analyse', 'Trigger pipeline', 'Analyse'],
      ['analyse', 'Re-analyse', 'Analyse again'],
      ['analyse', "'Analyze failures'", "'Deep analyse'"],
      ['deep-analyse', 'Run Deep Analysis', 'Deep analyse'],
      ['runs-not-builds', '`${n} builds in window`', '`${n} runs in window`'],
      ['runs-not-builds', '3 of 4 builds failed', '3 of 4 runs failed'],
      ['runs-not-builds', "'1 build, with failures'", "'1 run, with failures'"],
      ['live-runs', 'aria-label="Pipeline events"', 'aria-label="Run events"'],
      ['live-runs', 'No sessions match the current filter.', 'No runs match the current filter.'],
    ]
    for (const [id, retired, kept] of cases) {
      const rule = RETIRED.find((r) => r.id === id)
      expect(rule, id).toBeDefined()
      expect(rule?.pattern.test(retired), `${id} matches: ${retired}`).toBe(true)
      expect(RETIRED.some((r) => r.pattern.test(kept)), `no rule matches: ${kept}`).toBe(false)
    }
    // Words that stay: a software release, a release's gate, an identifier, a retention period.
    for (const kept of ['Release gate', 'Evaluate gate', 'promoteSlot.open(id)', 'Retention & purge', 'retention-holds', 'Promote to Defect', 'pipeline_runs']) {
      expect(RETIRED.some((r) => r.pattern.test(kept)), kept).toBe(false)
    }
  })

  it('a planted use fails, a comment does not, and a stale or short list entry fails (positive control)', () => {
    const planted = {
      '/src/pages/Planted.tsx': 'export const A = () => (\n  <button>Promote out</button> // Promote out, in a comment\n)\n/* Trigger pipeline, in a block comment */\n',
      '/src/pages/Clean.tsx': '// Retention holds\nexport const B = 1 /* On hold */\nconst url = "https://example.test/a" // Place hold\n',
    }
    const found = scan(planted)
    expect(found.map((f) => `${f.path}:${f.line}:${f.id}`)).toEqual(['/src/pages/Planted.tsx:2:quarantine-promote'])
    expect(judge(found, [])).toEqual([
      '/src/pages/Planted.tsx:2 uses a retired label (say "End quarantine"): <button>Promote out</button>',
    ])
    // Listed with the right count: accepted. Listed with another count, or listed and gone: refused.
    const entry: Pending = { path: '/src/pages/Planted.tsx', id: 'quarantine-promote', lines: 1, why: 'a planted use, listed for the control' }
    expect(judge(found, [entry])).toEqual([])
    expect(judge(found, [{ ...entry, lines: 2 }])).toHaveLength(1)
    expect(judge([], [entry])).toEqual(['/src/pages/Planted.tsx no longer uses the retired "quarantine-promote" label: delete its entry from PENDING'])
    // An address in a string is not a comment.
    expect(withoutComments('/src/x.ts', 'const u = "https://example.test/x"')).toBe('const u = "https://example.test/x"')
  })
})
