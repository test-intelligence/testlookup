/**
 * TM-1 I6: importing Gherkin feature files. The answers are what the server gives for `FEATURE`; the rows are its
 * scenarios, numbered by the line they start on. Several files (`FEATURE_FILES`) go as one `.zip`: the rows are
 * then numbered over all of them, and each says its file and line.
 *
 * CONSUMERS: `tests/ci-e2e/test-management-import.spec.ts`, `tests/visual/prod-test-library.visual.spec.ts`.
 */
import { PROJECT_ID } from './fixtures'
import { importedCaseId } from './fixtures-test-library'

export const FEATURE_FILE = 'checkout.feature'
export const FEATURE_TEXT =
  'Each scenario is a test case. A scenario that was imported before is left as it is: choose Update existing cases to update its test case.'
export const FEATURE_TEXT_UPSERT =
  'Each scenario is a test case. A scenario that was imported before updates its test case: its title, feature, rule, background, description, steps, examples and tags become what the file says. The rest of the test case stays.'

export const FEATURE = `# Owned by the payments team
@payments
Feature: Checkout
  As a customer I want to pay for my basket.

  Background:
    Given a customer with a full basket

  Scenario: Pay with a saved card
    When I pay with the saved card
    Then the order is paid

  Scenario: Pay by bank transfer
    When I choose bank transfer
    Then the order waits for the payment

  Scenario Outline: Refuse an expired <card>
    When I pay with an expired <card>
    Then I am asked for another card

    Examples:
      | card       |
      | Visa       |
      | Mastercard |

  Scenario:
    When I leave the page
    Then the basket is kept

  Scenario: Pay with a saved card
    When I pay with the saved card
    Then the order is paid
`

export const SAME_NAME =
  'Another scenario of this feature has the same name. An update tells them apart by their order, so give each a name of its own.'

const ROWS: [number, string, string | null, string[]][] = [
  [9, 'create', 'Pay with a saved card', []],
  [13, 'create', 'Pay by bank transfer', []],
  [17, 'create', 'Refuse an expired <card>', []],
  [26, 'invalid', null, ['The scenario needs a name (3 to 500 characters).']],
  [30, 'duplicate', 'Pay with a saved card', ['Same title, objective, steps and expected result as the scenario in line 9.']],
]

function answer(applied: boolean) {
  return {
    project_id: PROJECT_ID, dry_run: !applied, file_name: FEATURE_FILE, format: 'gherkin', mapping_report: null,
    headers: {
      recognised: ['Feature', 'Background', 'Scenario', 'Steps', 'Examples', 'Tags'],
      ignored: ['Feature description', 'Comments'], unknown: [],
    },
    summary: { rows: 5, create: 3, duplicate: 1, invalid: 1, created: applied ? 3 : 0 },
    rows: ROWS.map(([row, outcome, title, reasons]) => ({
      row, outcome: applied && outcome === 'create' ? 'created' : outcome, title, reasons,
      // The file has the name twice: the second is told so, also when it is not imported.
      warnings: row === 30 ? [SAME_NAME] : [],
      duplicate_of: outcome === 'duplicate' ? { case_id: null, title: null, row: 9 } : null,
      case_id: applied && outcome === 'create' ? importedCaseId(row) : null,
    })),
  }
}

export const featureDryRun = () => answer(false)
export const featureApplied = () => answer(true)

// ── several feature files ────────────────────────────────────────────────────

export const FEATURES_FOLDER = 'features'
export const FEATURES_ZIP = `${FEATURES_FOLDER}.zip`
export const LOOSE_ZIP = 'feature-files.zip'
const LOGIN = `Feature: Login

  Scenario: Sign in with a password
    Given a registered customer
    When I sign in
    Then I see my orders
`
const BROKEN = `Feature: Returns
  Scenario: Send an item back
    Given a delivered order
  and then some
`
/** The folder a person chooses, by the path of each file in it. Two of its files are not feature files of the project. */
export const FEATURE_FILES: Record<string, string> = {
  'login.feature': LOGIN,
  'shop/checkout.feature': FEATURE,
  'shop/returns.feature': BROKEN,
  'README.md': '# Features\n',
  'node_modules/pkg/sample.feature': LOGIN,
}
export const FEATURE_PATHS = ['login.feature', 'shop/checkout.feature', 'shop/returns.feature']
export const NOT_READ =
  "The feature file could not be read. Line 4: 'and then some' is not expected here."
export const SCENARIO_DIFFERS =
  'This scenario has a test case already, and the two differ. To update the test case, import with Update existing cases (--update on the command line).'
export const CHECKOUT_CASE_ID = '3c4d5e6f-0000-4000-8000-000000000009'

interface FileRow {
  row: number
  file: string
  line: number | null
  title: string | null
  /** What the row is when cases are only added, and when they are also updated. */
  create: string
  upsert: string
  reasons?: string[]
  warnings?: string[]
}

/**
 * The project has one of the scenarios already, `Pay with a saved card`, as an earlier `checkout.feature` had it
 * (one step, no background, no tag). Rows are numbered over the files in the order of their paths.
 */
const FILE_ROWS: FileRow[] = [
  { row: 1, file: 'login.feature', line: 3, title: 'Sign in with a password', create: 'create', upsert: 'create' },
  { row: 2, file: 'shop/checkout.feature', line: 9, title: 'Pay with a saved card', create: 'duplicate', upsert: 'update' },
  { row: 3, file: 'shop/checkout.feature', line: 13, title: 'Pay by bank transfer', create: 'create', upsert: 'create' },
  { row: 4, file: 'shop/checkout.feature', line: 17, title: 'Refuse an expired <card>', create: 'create', upsert: 'create' },
  { row: 5, file: 'shop/checkout.feature', line: 26, title: null, create: 'invalid', upsert: 'invalid', reasons: ['The scenario needs a name (3 to 500 characters).'] },
  { row: 6, file: 'shop/checkout.feature', line: 30, title: 'Pay with a saved card', create: 'create', upsert: 'create', warnings: [SAME_NAME] },
  { row: 7, file: 'shop/returns.feature', line: null, title: null, create: 'invalid', upsert: 'invalid', reasons: [NOT_READ] },
]

const change = (field: string, label: string, over: Record<string, unknown>) => ({
  field, label, before: null, after: null, steps: null, parameters: null, requirement_links: null, custom_fields: null,
  shared_steps: null, files: null, ...over,
})
/** What the update of `Pay with a saved card` changes. */
const CHECKOUT_CHANGES = [
  change('preconditions', 'Preconditions', { after: 'Given a customer with a full basket' }),
  change('steps', 'Steps', { steps: [
    { position: 1, kind: 'changed', part: 'action', before: 'When I pay', after: 'When I pay with the saved card' },
    { position: 2, kind: 'added', part: null, before: null, after: 'Then the order is paid' },
  ] }),
  change('tags', 'Tags', { before: [], after: ['payments'] }),
]

/** What the server answers for the folder as a `.zip`: its check, or (`applied`) its import. */
export function featuresAnswer(mode: 'create' | 'upsert', applied = false, fileName = FEATURES_ZIP) {
  const done: Record<string, string> = { create: 'created', update: 'updated' }
  const rows = FILE_ROWS.map((one) => {
    const outcome = one[mode]
    const differs = outcome === 'duplicate'
    const update = outcome === 'update'
    return {
      row: one.row, outcome: applied ? done[outcome] ?? outcome : outcome, title: one.title,
      source_file: one.file, source_line: one.line,
      reasons: [...(one.reasons ?? []), ...(differs ? [SCENARIO_DIFFERS] : [])], warnings: one.warnings ?? [],
      duplicate_of: differs ? { case_id: CHECKOUT_CASE_ID, title: one.title, row: null } : null,
      case_id: update ? CHECKOUT_CASE_ID : applied && outcome === 'create' ? importedCaseId(one.row) : null,
      changed_fields: update ? CHECKOUT_CHANGES.map((one_) => one_.field) : [],
      changes: update ? CHECKOUT_CHANGES : null,
      new_status: null,
    }
  })
  const count = (outcome: string) => FILE_ROWS.filter((one) => one[mode] === outcome).length
  return {
    project_id: PROJECT_ID, dry_run: !applied, file_name: fileName, format: 'gherkin', mode, mapping_report: null,
    headers: {
      recognised: ['Feature', 'Background', 'Scenario', 'Steps', 'Examples', 'Tags'],
      ignored: ['Feature description', 'Comments', '2 other files'], unknown: [],
    },
    summary: {
      rows: FILE_ROWS.length, create: count('create'), duplicate: count('duplicate'), invalid: count('invalid'),
      update: count('update'), unchanged: 0, conflict: 0,
      created: applied ? count('create') : 0, updated: applied ? count('update') : 0,
    },
    rows,
  }
}
