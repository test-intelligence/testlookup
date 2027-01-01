# Jest sample

Smallest possible Jest project that streams to TestLookup live.

## What's in here

```
jest_smoke/
├── testlookup.properties   ← config; found by the reporter
├── jest.config.js          ← registers the reporter
├── package.json
└── smoke.test.js           ← regular Jest tests; no TestLookup imports
```

## Run it

1. **Generate an API key.** As an ADMIN, open
   **Admin → Project → Streaming API keys** in TestLookup. Copy the `testlookup.properties` content shown
   with the new key and paste it over the placeholder file in this directory.

2. **Build and install the reporter.** It is not on npm yet, so pack it from this repository:

   ```bash
   cd ../../../js
   npm ci
   npm run build
   npm pack
   cd ../examples/js/jest_smoke
   npm install
   npm install --no-save ../../../js/testlookup-reporter-1.0.0.tgz
   ```

3. **Run:**

   ```bash
   npm test
   ```

One test fails and one is skipped on purpose, so `npm test` exits with 1.

Without a configuration (move `testlookup.properties` away and unset the `TESTLOOKUP_*` variables) the
reporter logs a warning and stays inactive. The tests still run.

## What you'll see

- **TestLookup → Runs → Live** — the run appears under the launch label `Smoke suite` (from
  `testlookup.launch`), and the counts tick up as the tests finish.
- **Runs / Overview / Failures / Trends** — when Jest exits, the reporter closes the live session, the server
  finalises the run, and it appears on the other pages within a few seconds.

## CI wiring

Set the build and branch per run without touching the file:

```bash
TESTLOOKUP_BUILD=$BUILD_NUMBER \
TESTLOOKUP_BRANCH=$GIT_BRANCH \
TESTLOOKUP_COMMIT=$GIT_COMMIT \
npm test
```

Keep the key in your CI secret store and pass it as `TESTLOOKUP_API_KEY`. Environment variables win over the
file. Every key is listed in [client/js/README.md](../../../js/README.md#configuration).
