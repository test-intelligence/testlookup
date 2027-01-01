# Sample Test Results

Example test result files in six of the formats TestLookup ingests. Use them to:

- Verify your TestLookup installation ingests correctly
- Learn the expected file structure before building your own reporter
- Try the upload flow (`make demo` uploads the JUnit files automatically on a development stack)

## Files

| Directory | Format | Tests | Failures | Description |
|-----------|--------|-------|----------|-------------|
| `junit/auth-suite.xml` | JUnit / Surefire XML | 6 | 2 + 1 skipped | Auth flow: login, register, password reset, OAuth |
| `junit/payment-suite.xml` | JUnit / Surefire XML | 8 | 1 + 1 error | Payment processing: charges, refunds, gateway timeout, race condition |
| `allure/allure-results.json` | Allure JSON | 4 | 1 + 1 broken | Search feature: keyword, empty query, pagination bug, special chars crash |
| `cypress/cypress-results.json` | Cypress (Mochawesome) JSON | 5 | 1 + 1 pending | E2E checkout flow: add to cart, discount, purchase, gateway error |
| `playwright/playwright-results.json` | Playwright JSON | 4 | 1 + 1 flaky | User profile: display name, avatar, password complexity, concurrent edit |
| `pytest/pytest-results.json` | pytest-json-report JSON | 7 | 1 + 1 error, 2 skipped | Inventory: reserving and releasing stock, overselling, warehouse sync |
| `nunit/nunit3-results.xml` | NUnit 3 XML | 6 | 1 + 1 error, 1 skipped | Shipping: rates, free shipping threshold, address labels |

TestLookup also ingests TestNG XML, Robot Framework `output.xml`, Visual Studio TRX, xUnit.net v2 XML, Cucumber JSON and a zip archive of result files (for example an Allure results directory). There are no samples for those formats here; the upload API detects every format from the file content. Cypress and Playwright parsing are behind the `cypress_ingest` and `playwright_ingest` feature flags, which are on by default (see [docs/operations/feature-flags.md](../docs/operations/feature-flags.md)).

## Email report samples

Open the [role comparison](email-reports/index.html) to see the email each of the nine human roles receives for the same fictional Checkout Web run. Select two roles to compare their subjects, recipients and HTML layouts. Each role also has a plain-text copy and a multipart `.eml` file you can open in a mail client. The samples use the default role settings and a run marked as having reviewed AI analysis.

Choose **Multi-project summary** for the same recipients' seven-day summary of Checkout Web and Orders API. The [mixed-role sample](email-reports/consolidated/mixed-roles.html) shows what one person receives with QA Lead access in Checkout Web and Viewer access in Orders API.

To regenerate the emails, run `PYTHONPATH=backend python samples/email-reports/generate.py` from the repository root with the backend dependencies installed. The generator captures every message locally and packages both comparisons and the mixed-role example in `samples/email-reports.zip`.

## Uploading manually

```bash
# Via the CLI (install it with `pip install ./cli`; --project is the project UUID):
testlookup upload file samples/junit/auth-suite.xml --project <project-uuid> --build demo-1 --wait
testlookup upload file samples/allure/allure-results.json --project <project-uuid> --build demo-2 --format allure

# Or every .xml, .json and .trx file in one directory:
testlookup upload dir samples/junit --project <project-uuid> --build demo-3

# Via curl, with an API key (or -H "Authorization: Bearer <access token>"): <!-- gitleaks:allow -- documented identifier or placeholder, not a credential -->
curl -X POST http://localhost:8000/api/v1/ingest/file \
    -H "X-API-Key: qai_your_api_key_here" \
    -F "file=@samples/junit/auth-suite.xml" \
    -F "project_id=<project-uuid>" \
    -F "build_number=demo-1" \
    -F "format=auto"
```

The CLI reads the server URL and credentials from `testlookup auth login` or from `TESTLOOKUP_URL` and `TESTLOOKUP_API_KEY`; see [cli/README.md](../cli/README.md). Uploading needs the QA_ENGINEER role or higher on the project.

## Licensing

All sample data in this directory is original, synthetic, and released into the public domain (CC0 1.0). No real test results, stack traces, or proprietary information is included.
