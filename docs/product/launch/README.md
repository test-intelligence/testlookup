# Launch content

[Documentation home](../../README.md)

Source for the TestLookup launch content: getting started guides by role, use-case guides, technical blog posts, marketing material, and the diagrams and screenshots they use. It is written here first, checked against the code, and then ported to the website. Nothing in this folder is published by being merged.

## What is here

| Folder | Contents | Status |
|---|---|---|
| [inventory/](inventory/README.md) | The feature inventory every piece is checked against, the core use cases, and the claims checklist | Done for `main` at `efda6699e` |
| [getting-started/](getting-started/README.md) | Eleven getting started guides by role. Four were walked on a running instance (developer or SDET, QA engineer, QA lead or release manager, platform administrator). Seven are checked in code only and have no screenshots yet (tester, developer, release manager, project and product manager, QA manager, security reviewer, viewer) | Drafted and reviewed |
| [diagrams/](diagrams/README.md) | The diagrams, made with Gemini, and the prompts they were made from | One per guide and per blog post, plus the index diagram |
| [guides/](guides/README.md) | Eight use-case guides: failure analysis, flaky tests, release tracking and Go or No-Go, test case management, quality metrics and execution coverage, reports and sharing, AI and LLM setup, agents and assistants | Drafted and reviewed |
| [blog/](blog/README.md) | Five technical blog posts: how the release gate decides, how flaky tests are scored, a failed test from upload to root cause, a local model and offline mode, connecting an AI assistant through the MCP server | Drafted and reviewed |
| [marketing/](marketing/README.md) | Messaging guide, launch FAQ, launch announcement, emails, social posts, one-pagers by role, comparison notes, social cards and a product overview graphic | Drafted and reviewed |

## Rules for everything in this folder

1. **The code decides.** Write from the [inventory](inventory/README.md) and the source, never from the website. When a page here and the code disagree, the page is wrong.
2. **Walk it.** A guide's steps are done on a running instance of the commit it describes before it is merged. A blog post explains the code and is checked against the code. Steps that need something the test instance does not have (a language model, Jira, a Docker install) are checked in code and are not described as seen.
3. **Check the claims list.** The [claims checklist](inventory/README.md#claims-checklist) lists what the product does not do. Launch copy must not say any of it.
4. **Say the defaults.** Name the role a step needs, the feature flag and its default, and whether a model or an outside service is needed. Offline mode is on by default and blocks hosted models and outbound integrations.
5. **Plain English.** Short sentences, second person, the words a reader would find on any software product site. No hype, and no words such as "seamless", "robust" or "leverage".
6. **Real pictures.** Screenshots come from a running instance of the described commit, with data on every day of a chart, and are recaptured as a set. Diagrams are made with Gemini from the [recorded prompts](diagrams/prompts.md), and every label is checked against the code and names something that exists.
7. **An independent review.** Each piece is checked against the code by a reviewer who did not write it, and the findings are fixed before merge. [How launch content is reviewed](REVIEW.md) describes the check and the record it leaves. [A demo instance for writing and screenshots](demo-instance.md) says how to start one.

## Order of work

Each item is a separate working session with its own review.

1. Feature inventory and claims checklist. Done.
2. Getting started guides by role. Done.
3. Use-case guides, one per core use case in the [inventory](inventory/README.md#core-use-cases). Done. Collecting results and running it yourself are covered by the developer and administrator getting started guides.
4. Technical blog posts: how the release gate decides, how flaky tests are scored and quarantined, what happens to a failed test from upload to analysis, running with a local model and what offline mode blocks, connecting an AI assistant through the MCP server. Done.
5. Marketing material: messaging guide, launch announcement, emails and social posts, one-pagers by role, comparison notes, graphics. Done.
6. Port to the website repository, with a fresh set of screenshots from the release being announced.

## Keeping it current

The inventory names the commit it was checked against. Before a later session writes from it, compare that commit with the current `main` (`git log --oneline efda6699e..HEAD -- backend frontend cli mcp client`) and re-check the sections that changed. Documentation rules for the whole repository are in [documentation maintenance](../../maintainers/maintenance.md).
