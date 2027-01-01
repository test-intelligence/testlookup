/**
 * Issue 998: "A test finds no stored value (for example `QA_ENGINEER`, `slm`, `NO_GO`) in rendered text
 * outside 'Technical details'." This is that check, shared by the tests of every page it covers
 * (`content/stored-values.test.tsx` and one test in each touched page's own test file).
 *
 * WHAT IS A STORED VALUE
 * 1. Every member of the vocabularies below. They are read from the real enums and unions in `src/types`
 *    (and the two services that declare their own), so a value added there is checked from that day on.
 * 2. Any token with the SHAPE of a stored value, whichever enum it came from: `SNAKE_CASE`, `snake_case`
 *    or `dotted.snake_case` (`feature_flag.updated`).
 *
 * HOW A VALUE IS FOUND
 * - A distinctive value (`QA_ENGINEER`, `slm`, `GO`) is found as a whole word, case-sensitively, anywhere in
 *   the rendered text: "Go" and "LLM" are words, `GO` and `llm` are stored values.
 * - A value that is also an ordinary lower-case English word (`auto`, `failed`, `agent`: `ORDINARY_WORDS`)
 *   cannot be told from prose inside a sentence, so it is found when it is the WHOLE text of an element
 *   (`<option>auto</option>`, `<span>completed</span>`).
 *
 * WHAT IS NOT RENDERED TEXT
 * Text inside `[data-technical-details]` (the "Technical details" toggle), `<code>`, `<pre>`, and attributes
 * (`title`, `value`): that is where the stored key is allowed to stay for an administrator.
 */
import { ALL_ROLES } from '@/types/permissions'
import { TIER_ORDER } from '@/types/agentOps'
import { FAILURE_CATEGORIES, INVOCATION_STATUSES } from '@/types/agentInvoke'
import {
  CANDIDATE_TIERS, DEFAULT_GATES, EVAL_VERDICT_LABELS, ITEM_STATUSES, METRIC_KINDS, RUN_STATUSES as EVAL_RUN_STATUSES,
  SHADOW_LABEL_STATUSES,
} from '@/types/aiEval'
import { RUN_STATUSES } from '@/types/retention'
import { ENGINE_NAME } from '@/content/labels'
import {
  DEFAULT_HARD_CAPS, DEFAULT_PASS_RATE_BANDS, DEFAULT_THRESHOLDS, DEFAULT_WEIGHTS,
} from '@/services/policyService'
import agentSource from '@/types/agent.ts?raw'
import agentConfigSource from '@/types/agentConfig.ts?raw'
import deepSource from '@/types/deep-investigation.ts?raw'
import releasesSource from '@/types/releases.ts?raw'
import activitySource from '@/services/activityService.ts?raw'
import appSettingsSource from '@/services/appSettingsService.ts?raw'
import searchServiceSource from '@/services/searchService.ts?raw'
import searchSource from '@/types/search.ts?raw'
import statusVocabularySource from '@/components/ui/statusVocabulary.ts?raw'

/** The string members of `export type Name = 'a' | 'b'` in a source file. */
export function unionOf(source: string, typeName: string): string[] {
  const match = new RegExp(`export type ${typeName}\\s*=([^;{]*?)(?:\\n\\n|\\nexport |\\n/\\*\\*|$)`, 's').exec(source)
  const members = match ? [...match[1].matchAll(/'([^']+)'/g)].map((m) => m[1]) : []
  if (members.length === 0) throw new Error(`storedValues: no union members found for type ${typeName}`)
  return members
}

/** The string members of every `property: 'A' | 'B'` (or `property?:`) in a source file. */
export function propertyUnion(source: string, property: string): string[] {
  const members = new Set<string>()
  for (const match of source.matchAll(new RegExp(`\\b${property}\\??:\\s*((?:'[^']+'(?:\\s*\\|\\s*)?)+)`, 'g'))) {
    for (const member of match[1].matchAll(/'([^']+)'/g)) members.add(member[1])
  }
  if (members.size === 0) throw new Error(`storedValues: no union found for property ${property}`)
  return [...members]
}

export const STORED_VOCABULARIES = {
  roles: [...ALL_ROLES],
  modelTiers: [...new Set([...TIER_ORDER, ...unionOf(agentConfigSource, 'AgentTier')])],
  verdicts: [...new Set([...propertyUnion(deepSource, 'recommendation'), ...propertyUnion(releasesSource, 'verdict')])],
  pipelineStatuses: [...new Set([...unionOf(agentSource, 'PublicPipelineStatus'), ...INVOCATION_STATUSES])],
  workflowReviewPolicies: unionOf(agentConfigSource, 'ReviewPolicy'),
  toolPermissions: unionOf(agentConfigSource, 'ToolPermission'),
  activityCategories: unionOf(activitySource, 'ActivityCategory'),
  actorTypes: unionOf(activitySource, 'ActorType'),
  policyFields: [
    ...Object.keys(DEFAULT_THRESHOLDS), ...Object.keys(DEFAULT_PASS_RATE_BANDS), ...Object.keys(DEFAULT_HARD_CAPS),
    ...Object.keys(DEFAULT_WEIGHTS),
  ],
  // The three places PR 1003 left (search results, engine names, the evaluation page).
  /** What a search result is, how a search was answered. */
  searchKinds: unionOf(searchSource, 'SearchEntityType'),
  searchModes: unionOf(searchServiceSource, 'SearchType'),
  /** A test's or a run's status as it is stored (`FAILED`, `IN_PROGRESS`): what a result's second line carried. */
  resultStatuses: [...new Set([...unionOf(statusVocabularySource, 'ResultStatus').map((status) => status.toUpperCase()), ...RUN_STATUSES])],
  failureCategories: [...FAILURE_CATEGORIES],
  /**
   * The engine that produced a result: the modes an administrator chooses, a replay's candidate tiers, and every
   * path or source the label map names (`react_agent`, `human_corrected`): a name given there is checked here.
   */
  analysisEngines: [...new Set([...unionOf(appSettingsSource, 'AnalysisMode'), ...CANDIDATE_TIERS, ...Object.keys(ENGINE_NAME)])],
  /** The evaluation page: tasks, the agents' class names, verdicts, a run's / an item's / a label's state. */
  evalTasks: DEFAULT_GATES.map((gate) => gate.task_type),
  evalAgents: [...new Set(DEFAULT_GATES.map((gate) => gate.agent_name))],
  evalVerdicts: Object.keys(EVAL_VERDICT_LABELS),
  evalStates: [...new Set([...EVAL_RUN_STATUSES, ...ITEM_STATUSES, ...SHADOW_LABEL_STATUSES, ...METRIC_KINDS])],
} as const

/** Every stored value the check knows by name. */
export const STORED_VALUES: readonly string[] = [...new Set(Object.values(STORED_VOCABULARIES).flat())]

/**
 * Stored values that are also ordinary lower-case words. Inside a sentence they are prose ("the system
 * default", "3 failed"); as the whole text of an element they are a stored print. A NEW enum value is not in
 * this list, so it is treated as distinctive until someone decides otherwise here.
 */
export const ORDINARY_WORDS: ReadonlySet<string> = new Set([
  'auto', 'deterministic', 'completed', 'failed', 'passed', 'user', 'system', 'agent', 'runs', 'analysis',
  'release', 'quality', 'configuration', 'membership', 'integration', 'reproducibility',
  // Search: a result's kind and how it was found.
  'suite', 'defect', 'keyword', 'semantic', 'hybrid',
  // Engines: the words the analysis router stores that are also prose ("the rules", "a hint", "blocked").
  'rules', 'mixed', 'hint', 'manual', 'blocked', 'unknown', 'embedding', 'investigator',
  // Evaluation: a verdict, a run's or an item's state, a task.
  'pass', 'fail', 'queued', 'running', 'partial', 'correct', 'incorrect', 'unscored', 'error', 'pending', 'replay',
  'classification',
])

/**
 * `SNAKE_CASE`, `snake_case` and `dotted.snake_case` (`feature_flag.updated`): the shape of a stored value,
 * whatever enum it is from. Not part of a path, a URL or an e-mail address.
 */
const STORED_SHAPE = /(?<![\w.@/-])[A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z0-9]+)*(?:_[A-Za-z0-9]+)+(?:[._][A-Za-z0-9]+)*(?![\w@/-])/g

const SKIP = '[data-technical-details], code, pre, script, style'

const escape = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

export interface StoredValueHit {
  value: string
  /** The text it was found in, shortened. */
  where: string
}

export interface StoredValueOptions {
  /** Tokens that are data in this fixture, not stored values (a username such as `qa_engineer`). */
  allow?: readonly string[]
  /** More values to look for by name (a page's own vocabulary the types do not declare). */
  also?: readonly string[]
  /** The fewest characters of text the root must render: an empty render is a failure, not a pass. */
  minText?: number
}

/** Every stored value printed under `root`, outside technical details. `[]` when the page reads in words. */
export function findStoredValues(root: Element, options: StoredValueOptions = {}): StoredValueHit[] {
  const allow = new Set(options.allow ?? [])
  const values = [...STORED_VALUES, ...(options.also ?? [])].filter((value) => !allow.has(value))
  const distinctive = values.filter((value) => !ORDINARY_WORDS.has(value))
  const byName = distinctive.length
    ? new RegExp(`(?<![\\w.-])(?:${distinctive.map(escape).sort((a, b) => b.length - a.length).join('|')})(?![\\w-]|\\.\\w)`, 'g')
    : null
  const hits: StoredValueHit[] = []
  const walker = root.ownerDocument.createTreeWalker(root, 4 /* NodeFilter.SHOW_TEXT */)
  let rendered = 0
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const parent = node.parentElement
    const text = node.textContent ?? ''
    if (!parent || !text.trim() || parent.closest(SKIP)) continue
    rendered += text.trim().length
    const where = text.trim().slice(0, 80)
    const found = new Set<string>()
    for (const match of text.matchAll(STORED_SHAPE)) found.add(match[0])
    if (byName) for (const match of text.matchAll(byName)) found.add(match[0])
    // An ordinary word that is the whole text of its element.
    const whole = (parent.textContent ?? '').trim()
    if (values.includes(whole)) found.add(whole)
    for (const value of found) if (!allow.has(value)) hits.push({ value, where })
  }
  const minText = options.minText ?? 40
  if (rendered < minText) {
    throw new Error(`storedValues: only ${rendered} characters of text were rendered (expected at least ${minText}); nothing was checked`)
  }
  return hits
}

/** Fails, naming each value and where it was printed. */
export function expectNoStoredValues(root: Element, options: StoredValueOptions = {}): void {
  const hits = findStoredValues(root, options)
  if (hits.length > 0) {
    const lines = hits.map((hit) => `  ${hit.value}  in "${hit.where}"`)
    throw new Error(`Stored values printed outside "Technical details" (issue 998):\n${[...new Set(lines)].join('\n')}`)
  }
}
