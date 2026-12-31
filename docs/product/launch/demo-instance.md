# A demo instance for writing and screenshots

[Launch content](README.md)

How a writer or reviewer starts a TestLookup instance with demo data, to walk a guide's steps and to capture screenshots. For how to install TestLookup for real use, see [Deployment](../../operations/deployment.md).

**How this page was checked:** checked in code only (`Makefile`, `docker-compose.yml`, `backend/scripts/seed_dev_data.py`). The commands were not run for this page.

## Before you start

- Docker with Compose, `make`, bash, curl and Python 3.
- A checkout of the commit the content describes. For launch content this is the tagged release, not a moving `main`.

## Start it

| You need | Command | What you get |
|---|---|---|
| The product without a language model | `make demo` | The core stack, the demo data, and the sample JUnit files in `samples/junit/` uploaded as runs into the first project. AI analysis uses the rules engine and the ML classifier |
| A local language model as well | `make dev-llm` | The core stack and the demo data with Ollama and ChromaDB, and the pinned models pulled. The first start downloads the models. It does not upload the sample JUnit files |

Both commands create `.env` if it is missing. When the stack is up:

- Dashboard: `http://localhost:3000`
- API documentation: `http://localhost:8000/api-docs`
- MCP server: `http://localhost:8002/mcp`

## Sign in

Choose a role under quick login on the sign-in page. The demo data has nine accounts. Quick login offers five of them: administrator, QA lead, QA engineer, tester and viewer. The other four (release manager, project manager, product manager and developer) can sign in only through `POST /api/v1/auth/dev-login?role=`. The passwords are random and are not printed, so quick login is the way in. Quick login exists in a development stack only.

Walk each guide as the role it is written for. A page that works for an administrator can refuse a QA engineer.

## What the demo data holds

The `seed-init` container loads it on the first start (`make dev-logs-seed` shows its progress):

- 9 users and 3 projects.
- At least one run a day for 30 days in each project, with passed, failed and skipped results, plus extra runs for chart edge cases, one of them in progress. Charts have data on every day.
- AI analysis results for failed tests, pipeline runs, failure groups and investigation findings.
- Authored test cases, test plans, test strategies, releases, and a stored decision for each run. No release has an evaluated gate: press **Evaluate gate** on a release before you capture it.
- Daily coverage snapshots for 30 days, and completed live sessions.

`make seed-data-reset` removes the demo data and loads it again.

## What it does not hold

Make these by hand before you capture the pages that show them:

- **Test plan runs.** The flag is on in a new instance, but the demo data has no run. Open a plan, choose **Runs**, then **Start a run**, and record a result for some steps.
- **Anything from an outside service.** Jira, GitHub, GitLab, hosted Slack and outbound webhooks are refused while offline mode is on, which is the default. A guide that needs one is checked in code and says so.
- **A hosted model.** Offline mode refuses hosted providers. Use `make dev-llm` for steps that need a model.

## Screenshots

- Capture every screenshot of a set from the same instance, on the same day.
- Record the date, the commit and the SHA-256 of each file with the set.
- The demo accounts and projects are invented. Do not capture an instance that holds real names, real test results or real addresses.

## Stop it

`make stop` stops the services and keeps the data. `make clean CONFIRM=yes` also deletes all of the instance's data.
