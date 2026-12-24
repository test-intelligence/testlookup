# Technical blog posts

[Launch content](../README.md)

TestLookup is open-source, self-hosted software test intelligence. Each post here explains how one part of it works inside: the rules, the order they run in, the numbers behind them, and what that part does not do. They are written for an engineer who is deciding whether to trust the product.

The posts explain; they do not walk you through the pages. For steps, use the [getting started guides by role](../getting-started/README.md) and the [use-case guides](../guides/README.md).

| Post | It explains |
|---|---|
| [How TestLookup decides Go or No-Go for a release](how-the-release-gate-decides.md) | How a run reaches a release, what the gate reads, the fixed order of its checks, the three verdicts, and how to use the verdict in a pipeline |
| [How TestLookup scores flaky tests and runs a quarantine](how-flaky-tests-are-scored.md) | The four-signal score and its weights, which report formats feed each signal, the recommendation, and the quarantine states |
| [From upload to root cause: what happens to one failed test](from-upload-to-root-cause.md) | Parsing, test identity and fingerprints, where each piece is stored, the task chain, the three analysis engines, review and corrections |
| [Running TestLookup with a local model: what offline mode blocks, and what it does not](local-model-and-offline-mode.md) | The steps between a prompt and the network, how notifications are judged, the paths offline mode never checks, and a checklist for a sealed install |
| [Connecting an AI assistant to TestLookup through MCP, with writes under a person's control](connecting-an-ai-assistant-with-mcp.md) | How the MCP server signs in, its read, direct-write and approval-gated tools, the approval flow, and where the gate stops |

## How these posts were checked

Each post was written from the source code and the reviewed guides, then checked statement by statement against the code by a reviewer who did not write it. Worked examples were recomputed by hand. Response examples are assembled from the code's schemas and are marked as trimmed; they are not captured output. No post was checked against a running instance: where behaviour at run time matters, the reviewed guides are the reference.
