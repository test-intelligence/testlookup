# Launch FAQ

[Marketing material](README.md)

Wording follows the [messaging guide](messaging.md).

## What it is

### What is TestLookup?

TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release. You run it on your own servers. It does not run your tests: your CI system and test framework stay as they are, and TestLookup reads the reports they produce. The [getting started guides](../getting-started/README.md) are split by role.

### Does it measure code coverage?

No. "Coverage" in TestLookup means execution coverage: which tests and suites ran in a time window. It does not import or report code coverage. The [quality metrics guide](../guides/quality-metrics.md) explains every figure on the Coverage page.

### Does it replace my test case management tool?

It depends on what you use that tool for. TestLookup holds authored test cases with versions, folders, your own fields, shared steps and attached files, a nine-state lifecycle with reviews, import and export, test plans that you can run again and again, with a result and a note for each step, and a matrix of requirements against test cases. It has no scheduling of manual runs. Manual results do not change pass rates; they count in a release's gate only when the project's gate policy says so. Test plan runs and requirements are on for a new install and off after an upgrade until an administrator turns them on. Read "Good to know" in the [test case guide](../guides/test-case-management.md) before you decide.

## Getting results in

### Which report formats does it read?

Eleven: JUnit, TestNG, Allure, Cypress, Playwright, pytest, Robot Framework, Cucumber, NUnit, TRX and xUnit. The format is detected from the file unless you name it. You can also post a JSON batch, or stream results live with a reporter SDK. Details are in [Getting started for developers and SDETs](../getting-started/developer-sdet.md).

### Is there a GitHub Action or Jenkins plugin?

No. A Jenkins, GitHub Actions or GitLab pipeline uploads results with the `testlookup` CLI or with `curl`, and both send an API key in the `X-API-Key` header. The CI step is in [Getting started for developers and SDETs](../getting-started/developer-sdet.md#6-add-the-upload-to-ci).

### Can I pip install the CLI?

Not from PyPI. Install it from a clone of the repository with `pip install ./cli`, or from the wheel that your own instance serves when its build includes one. It needs Python 3.11 or later. The reporter SDKs and the MCP server are not on a package registry either. See [step 4 of the developer guide](../getting-started/developer-sdet.md#4-install-the-cli-and-upload-from-a-terminal).

### Can a pipeline fail only on real failures?

Yes. `testlookup ci-verdict` compares a run's failed and broken tests with the project's quarantine list. It exits 0 when every failure is quarantined, 1 when at least one is not, and 2 when the verdict could not be computed. A test is quarantined only after a QA lead approves it. See [step 7 of the developer guide](../getting-started/developer-sdet.md#7-fail-the-pipeline-only-on-real-failures).

## Analysis and AI

### Does it need an AI model?

No. A rules engine classifies failures on a new install. In the default Auto mode an ML classifier takes over once it is trained, which needs 200 samples from your own instance. Flaky scores, the release gate, dashboards, reports and keyword search make no model call. A language model adds written explanations, Ask AI and the generation features. See the [AI setup guide](../guides/ai-and-llm-setup.md).

### Which language models can I use?

The provider setting takes eight values. Four are local: `ollama` (the default), `lmstudio`, `localai` and `vllm`. Four are hosted: `openai`, `gemini`, `anthropic` and `openrouter`. There is no Azure value and no generic OpenAI-compatible value. Hosted providers are refused until an administrator turns offline mode off. See the [AI setup guide](../guides/ai-and-llm-setup.md).

### Does my data leave my network?

`AI_OFFLINE_MODE` is `true` by default. While it is on, TestLookup refuses hosted models and outbound integrations such as Jira, GitHub, GitLab and webhooks. It also sends no telemetry, analytics or update check to the project. Offline mode is a rule inside the application, not a firewall. Single sign-on, Vault, trace export, the object-store endpoint, the ChromaDB host and the database URLs do not read that setting, so where they point is your decision. If you choose a hosted model provider, failure text goes to that provider. The post on [offline mode](../blog/local-model-and-offline-mode.md) lists every path.

### How accurate is the failure analysis?

The project publishes no accuracy figure. Each analysis stores a category, a confidence and which engine answered. Confidence is the engine's own estimate, not a probability. An answer under the threshold, 80 by default, is marked for review, and on a default install that includes every keyword-rule answer. A correction you record is reused the next time the same test fails in that project. See [From upload to root cause](../blog/from-upload-to-root-cause.md).

### Does a person have to approve AI output?

Not by default. The review gate records who accepted or rejected a report and blocks nothing until an administrator enforces it. Two things do wait by default. A quarantine starts only when an account with the QA Lead role approves it. Sixteen MCP tools that change data wait for a person to approve in the browser with a fresh MFA code. See the [agents and assistants guide](../guides/agents-and-assistants.md).

### Can an AI assistant use TestLookup?

Yes, through the MCP server in the repository. It has 92 tools (69 read-only, 23 that write); 24 read-only tools are loaded by default, and the operator loads the other sets with one setting. Of the 23, 6 write directly, 16 wait for a person's approval and one signs in. It acts as a TestLookup user or, where the operator allows it, as a scoped API key, so the assistant has exactly that account's role, narrowed by the key's scopes. Claude and Codex connect with a key or an access token. ChatGPT on the web needs OAuth sign-in, which is off by default. Claude can sign in the same way. Both were connected from their websites on 30 December 2026, for reading only. Its `preview_defect` tool only previews: a signed-in person files the defect at the address it returns, and no MCP tool creates a Jira issue. See [Connecting an AI assistant through MCP](../blog/connecting-an-ai-assistant-with-mcp.md).

## Flaky tests and releases

### How does it decide a test is flaky?

A test is intermittent when its results change between failed and not failed at least twice. The flakiness score is a weighted mean of four signals: result volatility 0.45, retry rate 0.25, environment instability 0.20 and duration variance 0.10. A test needs 5 results in the last 30 days to get a score, and no language model is involved. The score measures behaviour, so it cannot tell a flaky test from an intermittent product defect. See [How flaky tests are scored](../blog/how-flaky-tests-are-scored.md).

### Does a quarantine skip or disable the test?

No. A quarantined test still runs and its results are still stored and counted. The quarantine keeps its later failures from blocking the release gate, the run recommendation and `ci-verdict`. An approved quarantine lasts 14 days by default and is then rechecked. See the [flaky tests guide](../guides/flaky-tests.md).

### How is Go or No-Go decided?

The release gate is a fixed rule with no model. It takes the latest result of each test in the release and runs the test checks in a fixed order. Fewer than 5 tests with a passed, failed or broken result gives Not evaluated. Any failed or broken test that is not quarantined gives No-Go. A defect verdict is computed separately: an open Critical or High defect that affects the release gives No-Go. The worse of the two verdicts is kept, and it is Go only when no check matches. A QA lead evaluates the gate, and the verdict is stored with its blocking reasons. Read [How the release gate decides](../blog/how-the-release-gate-decides.md).

### Can someone override a No-Go?

Not for a release. The release verdict changes only when its inputs change and someone evaluates again. The recommendation for a single run is separate: it can read Conditional Go, and a QA lead can override it with a reason. The gate does not stop a release from being marked Released. See the [Go or No-Go guide](../guides/release-go-no-go.md).

## Running it

### Is there a hosted version?

No. TestLookup is self-hosted: you install it and run it on your own servers. To look at it before you install anything, open the repository in a [GitHub Codespace](https://codespaces.new/test-intelligence/testlookup?quickstart=1). It runs the full app with demo data on your Codespaces allowance. The [administrator guide](../getting-started/platform-administrator.md) lists the install paths.

### Which platforms and images are supported?

Install paths cover one machine with Docker Compose, Kubernetes, OpenShift, managed clouds and an air-gapped install from an offline bundle. The published images are built for linux/amd64. On Windows, run the commands from Git Bash or WSL. The one-machine install asks for about 8 GB of free memory. See the [administrator guide](../getting-started/platform-administrator.md#1-choose-an-install-path).

### How do I try it?

From a clone:

```bash
git clone https://github.com/test-intelligence/testlookup.git
cd testlookup
make quickstart
```

This builds the stack from source, loads demo projects and uploads sample reports. It needs Docker with Compose v2, Git, GNU Make, `curl` and `python3`, and the first build takes 10 minutes or more. Then open `http://localhost:3000`. A clone runs in development mode, so the sign-in page has **Quick Login** buttons that need no password: choose **Admin**. To install published images without a clone, follow [GETTING_STARTED.md](../../../../GETTING_STARTED.md).

### How do I verify a release?

CI records a signed build attestation for each application image: backend, frontend and mcp. The release workflow does the same for the installer, its checksum file, the digest manifest and the offline bundle, and the release installer checks them before it starts anything. To check an image yourself on release 0.1.1 or later, use `gh attestation verify` with the command in ["Good to know" in the administrator guide](../getting-started/platform-administrator.md#good-to-know). It needs a current GitHub CLI. These are attestations of how an image was built. The images themselves are not signed.

## Licence and project

### What does it cost?

Nothing. TestLookup is free and open source under the Apache License 2.0. Your own costs are the servers you run it on, and a hosted model provider if you choose one.

### Is it SOC 2, GDPR or HIPAA certified?

No. TestLookup holds no compliance certification. A compliance pack is a signed bundle of the evidence behind the decision on one release, which you can hand to an auditor. It does not make a release compliant with any standard. See the [reports and sharing guide](../guides/reports-and-sharing.md).

### Where is the source code?

The code is at https://github.com/test-intelligence/testlookup. [CONTRIBUTING.md](../../../../CONTRIBUTING.md) explains how to propose a change, and [SECURITY.md](../../../../SECURITY.md) explains how to report a vulnerability.
