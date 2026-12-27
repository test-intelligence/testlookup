# Proposal for evaluating sampled PR review

**Decision pending.** TestLookup requires a person to accept and approve every PR case. This proposal grants no permissions and changes no gate. A project owner and QA lead would need a separate, recorded decision before introducing any change to that workflow.

## Run a comparison without changing approvals

1. Choose one project. Record the host, model, prompt and sandbox versions, sample dates and material risks. Keep hidden cases, access control, payments, personal data and other high-impact changes under full review.
2. For four weeks, randomly flag one in four eligible PRs before reviewers see the output. Stratify by agent, person and unknown authorship and by change size. Include every proposed case in a selected PR. Keep review and approval of all PRs unchanged.
3. Have a second reviewer independently check the selected cases against the original requirements, without seeing the author label or first verdict. Resolve disagreements with the QA lead. Record incorrect expectations, missed requirements and failures to detect seeded faults.
4. Compare the sample with the complete cohort. Count PRs and cases separately. Report missing evidence, unsigned or ambiguous CI links, author corrections, repeated revisions and retention gaps. Allow 30 days after merge to observe later rejections, retirements and linked defects. Collect aggregate counts before snapshot expiry. Never copy private tests into the study report.

## Decide with the project owner

The [trust report](../../user-guide/pull-request-drafts.md#trust-report-by-pr-author) suppresses percentages for small samples. That display minimum cannot establish safety. Set the tolerable missed-defect rate and confidence bound with the owner **before** the study. For example, even zero misses in 30 independent PRs leaves a one-sided 95% upper bound of about 9.5%. Repeated revisions of one PR do not increase the independent sample size.

Stop the study if reviewers find a missed critical defect, exposure of hidden content or an unreliable link to the reviewed commit. Keep full review where evidence is incomplete, the allowed risk is exceeded or the model or project changes materially. Record the reasons, affected cohort, rollback plan and expiry date for any future proposal. A future implementation would require a separate design, access review and tests. Agent approval and automatic activation remain prohibited.
