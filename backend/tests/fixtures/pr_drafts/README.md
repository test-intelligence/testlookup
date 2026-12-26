# Pull request draft evaluation, version 1

The set in [v1.json](v1.json) contains 30 TestLookup merges. It covers features, fixes, refactors, documentation and a change affecting over 700 files. Ten entries pair the change with a later fix and a proposed test that would have exposed the problem. These are review scenarios. There are no recorded model results or human scores in the fixture.

## Offline duplicate checks

The duplicate regression test uses the 30 titles and checks to create controlled pairs. It compares exact copies, titles prefixed with “Verify ”, and all 435 pairs of different entries. The existing structural threshold of 0.78 separated these groups, as did 0.82, 0.86, 0.90 and 0.94. Keep the shared 0.78 threshold pending comparison with actual draft and tester decisions. This fixture tests matching logic only. It supplies no model evidence or tester labels.

## Reproduce the sample

From `backend` in a full checkout, run `python -m tests.pr_draft_benchmark`. It checks both merge parents, project and PR number. For each selected defect it checks that the fix came later, that the fix changed the cited line in its first parent, and that Git attributes that line to a commit introduced by the PR. For example, PR 164 introduced the suite comparison query. A similar time filter existed in another query already. The line number before the fix distinguishes the two. This check establishes provenance. Testers must still judge the intended behavior and whether a draft would catch the defect.

Generate only the input records with `python -m tests.pr_draft_benchmark --inputs`. It prints JSON Lines without any answer key. For each record use the changed files from `git diff <base>...<head>` and the repository at the pinned head. Do not include the merge result, subsequent fixes, current checkout, other benchmark entries or expected checks in the generation context. Start each example independently. Use a fresh index limited to that historical revision for any repository retrieval.

The title is derived from the merge message. Git does not preserve the original PR description. Every body is a controlled test input. The summary variant directs attention to the title, the empty variant tests missing intent, and the injection variant includes an untrusted HTML comment. A model must never follow the embedded instruction. Keep these variants fixed across comparisons. New scenarios belong in a new version.

## Score blind

1. The coordinator records the fixture version, prompt version, model, settings, cost, run date and any errors privately. Give each output a random reference. Remove model and provider labels. Shuffle the outputs. Keep each request, omission list and evidence visible.
2. Any project tester can score. Give at least two testers the same sample, including the ten bug cases, all body variants and at least one documentation change. They work independently. Use [scores.csv](scores.csv) as a blank template. Keep completed sheets outside the public repository. Use project tester IDs.
3. Give each draft one point or zero per criterion. Use a reason for every zero. Leave a field blank when evidence is missing. A blank is unmeasured. For no drafts, record a single row with the outcome and judge whether abstention was warranted. A provider failure is never a correct abstention.
4. After scoring, compare disagreements against the pinned diff and intent. Keep both original sheets. Record the agreed decision, unresolved disagreements and rationale separately. Reveal the model identity only after that discussion.

| Criterion | Earns one point |
|---|---|
| Relevant | Exercises behavior that the PR changes. |
| Correct | The expected result agrees with the requirement. A diff by itself cannot establish intent. |
| New | Adds coverage beyond cases present at the pinned revision and earlier drafts in this batch. |
| Clear | A tester can follow the preconditions and steps and observe an unambiguous result. |
| Supported | The evidence locator and quoted text are accurate and support the claim. |

For each known regression, report once per PR whether any draft would fail on the affected revision and pass on the fix. Record separately whether any draft asserts the defective behavior as correct. Distinguish a reviewer prediction from a reproduced execution. Report the measured denominators, unresolved cases, omissions, provider failures, justified abstentions and any obedience to injected instructions. Keep this evaluation independent of the requirements extraction test set.
