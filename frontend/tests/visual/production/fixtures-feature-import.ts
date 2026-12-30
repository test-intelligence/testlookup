/**
 * TM-1 I6: importing a Gherkin feature file. The answers are what the server gives for `FEATURE`; the rows are its
 * scenarios, numbered by the line they start on.
 *
 * CONSUMERS: `tests/ci-e2e/test-management-import.spec.ts`, `tests/visual/prod-test-library.visual.spec.ts`.
 */
import { PROJECT_ID } from './fixtures'
import { importedCaseId } from './fixtures-test-library'

export const FEATURE_FILE = 'checkout.feature'
export const FEATURE_TEXT =
  'Each scenario is a test case. The import does not update test cases from a feature file: a scenario that was changed since its last import is added as a new one.'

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

const ROWS: [number, string, string, string[]][] = [
  [9, 'create', 'Pay with a saved card', []],
  [13, 'create', 'Pay by bank transfer', []],
  [17, 'create', 'Refuse an expired <card>', []],
  [26, 'invalid', '', ['The scenario needs a name (3 to 500 characters).']],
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
      row, outcome: applied && outcome === 'create' ? 'created' : outcome, title, reasons, warnings: [],
      duplicate_of: outcome === 'duplicate' ? { case_id: null, title: null, row: 9 } : null,
      case_id: applied && outcome === 'create' ? importedCaseId(row) : null,
    })),
  }
}

export const featureDryRun = () => answer(false)
export const featureApplied = () => answer(true)
