# TestLookup: a brief for decision makers

[Marketing material](README.md)

*For an engineering director, a head of quality or a security lead who has to decide whether a team should try TestLookup. It takes five minutes to read. Every statement comes from the checked guides and the source code, and the limits are stated as plainly as the features.*

TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release, on your own servers.

## The decision in short

| Question | Answer |
|---|---|
| What is it? | A web application, an API and a command-line tool that read the test reports your pipelines already produce and keep their history |
| What does it cost? | Nothing to license: Apache License 2.0. You pay for the servers, and for a hosted model provider if you choose one |
| Where does it run? | On your own servers. There is no hosted version |
| Does it need AI? | No. Failure categories, flaky scores and the release gate work with no language model |
| Who supports it? | Volunteer maintainers. There is no paid support and no service-level agreement |
| How mature is it? | Pre-1.0. Only the latest release line and `main` get security fixes |
| Is it certified? | No. No certification, independent audit or penetration test exists |

## What changes for the team

- **One place for results.** Pipelines upload reports in 11 formats with the CLI or `curl`. TestLookup does not run tests and changes nothing in a pipeline or in test code.
- **Less repeated triage.** Failures are grouped by error text and put into six categories by rules, by a classifier trained on your own instance, or by a language model. A correction a QA engineer records is reused when the same test fails again in that project.
- **Flaky tests handled in the open.** Each test with enough history gets a score built from four signals. A QA lead approves every new quarantine, and a quarantine that fails its recheck is renewed without a new approval. TestLookup does not stop a quarantined test from running and still records its results.
- **A release decision on record.** The release gate is a rule with no model. It stores Go, No-Go or Not evaluated and names the tests and defects that block. A gate policy that an administrator publishes can make it stricter, for example by making test plan runs block. The release verdict cannot be overridden. A QA lead can complete a phase whose gate is not Go by recording a reason, and can override the separate recommendation for one run; both are recorded.
- **Evidence afterwards.** A compliance pack is a signed bundle of the evidence behind one release decision. It does not make a release compliant with any standard.

## Control over AI

- **Off the network by default.** `AI_OFFLINE_MODE` is `true` on a new install. While it is on, TestLookup refuses hosted model providers and outbound integrations such as Jira, GitHub, GitLab and webhooks. The operator can list notification hosts, such as an SMTP relay, that may still be reached.
- **Your choice of model.** The provider setting takes eight values: four local (`ollama`, the default, `lmstudio`, `localai`, `vllm`) and four hosted (`openai`, `gemini`, `anthropic`, `openrouter`). If you choose a hosted provider, failure text goes to that provider.
- **A rule, not a firewall.** Offline mode is enforced inside the application. Single sign-on, Vault, trace export, the object store, the ChromaDB address and the database URLs are not checked against that setting, so where they point is your decision.
- **People decide.** A quarantine starts only when a QA lead approves it. An AI assistant can call 92 tools (69 read-only, 23 that write); 24 read-only tools are loaded by default. Sixteen of the tools that write change data only after a person approves in the browser with a fresh MFA code. Review of AI run reports is recorded, and it blocks nothing until an administrator enforces it.
- **No accuracy figure.** Each analysis stores a category, a confidence and which engine answered. Confidence is the engine's own estimate. The project publishes no accuracy number.

## Security and data

- **No telemetry.** TestLookup sends no telemetry, analytics or update check to the project.
- **Access by role and project.** Five ranks, from Viewer to Admin, and membership of each project. An API key carries its owner's role, narrowed by the key's scopes. [Who can do what](../../overview.md#who-can-do-what) has the summary.
- **Sign-in.** Single sign-on and SCIM are built and off until the operator turns them on. Any user can enrol in MFA. Requiring MFA is off by default.
- **Build provenance.** CI records a signed build attestation for the backend, frontend and mcp images, and you can check one with `gh attestation verify`. The images themselves are not signed.
- **Reporting a vulnerability.** [SECURITY.md](../../../../SECURITY.md) gives the private reporting route and the supported versions. The threat analysis is in [THREAT_MODEL.md](../../../../THREAT_MODEL.md).

## What it asks of you

- **Servers.** One machine with Docker Compose, or Kubernetes or OpenShift. The one-machine install asks for about 8 GB of free memory. Published images are linux/amd64.
- **Services to run.** PostgreSQL, MongoDB, Redis and an object store, plus the workers.
- **TLS.** The Compose install has no TLS built in. Put it behind your own proxy.
- **An owner.** Someone installs it, upgrades it and keeps backups. Nobody outside your organisation does that for you.
- **Pipeline changes.** One upload step in each pipeline. There is no GitHub Action for uploading results and no Jenkins plugin, and the CLI is installed from a clone or from your instance, not from PyPI.

## What it does not do

- It does not measure code coverage. Execution coverage shows which tests and suites ran.
- It does not run, skip or retry tests.
- It does not stop a deployment by itself. A pipeline can read the verdict with `testlookup release gate` and act on the exit code.
- Managed cloud installs are not proven. Kubernetes overlays for EKS, AKS and GKE are rendered in CI, and no install on those services has been run.
- Value metrics is an estimate, not a measured saving. The project makes no claim about hours saved.

## How to evaluate it in a week

1. **Day 1: look.** Open the repository in a GitHub Codespace, or run `make quickstart` from a clone. Both load demo data.
2. **Day 2: your data.** Upload a week of reports from one real pipeline. Check the failure categories against what your engineers already know.
3. **Day 3: flaky tests.** A test needs 5 results in the last 30 days to get a score. Compare the list with the tests your team already distrusts.
4. **Day 4: a release.** Name a release in the uploads, evaluate the gate and read the blockers.
5. **Day 5: security review.** Give your security lead the [getting started guide for security reviewers](../getting-started/security-reviewer.md) and the threat model.

Then decide with the people who would use it: the [role guides](../getting-started/README.md) say what each of them can do in the first hour.

## Read next

- [How TestLookup fits with the tools you already have](comparison-notes.md), which includes when it is not the right choice
- [Launch FAQ](faq.md)
- [How TestLookup decides Go or No-Go for a release](../blog/how-the-release-gate-decides.md)
- [Running a local model and what offline mode blocks](../blog/local-model-and-offline-mode.md)
- [Getting started for platform administrators](../getting-started/platform-administrator.md)

**How this brief was checked:** written from the reviewed guides, the messaging guide and the source code at commit `efda6699e`, then checked claim by claim by a reviewer who did not write it. It was not checked on a running instance.
