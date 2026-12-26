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

## Run the comparison

Use a full, trusted checkout. Start in `backend`. Preparation reads the merge base and PR head for each entry. It uses Git objects, project-independent exclusions, and the production context builder. It sends nothing. It prints the prompt version, byte and item counts, omissions and input digests. A live run also applies project exclusions and the selected model's capacity. Historical Jira, knowledge and test library lookups are unavailable and excluded.

```bash
python -m tests.pr_draft_benchmark
python -m tests.pr_draft_evaluation prepare --bytes 30000
```

For an authorized live comparison, use the enabled TestLookup project bound to this repository. The operator must confirm its current sponsor, endpoint, spending cap and permission to send these historical changes to the configured provider. The run uses the installation's AI and offline policies, project budget and price checks. A paid model with no exact verified price stays blocked. The reference model name alone establishes no price or measured performance.

Set `PRIVATE` to a protected directory outside the checkout. With the project configured for the approved provider and model, run the command below once per model. Use a distinct output path for each. It may incur charges. A malformed answer gets one correction. A provider or admission failure stops the run. Inspect any partial records before deciding whether to rerun. No automatic resume or replacement of output files is performed.

```bash
python -m tests.pr_draft_evaluation run --project-id "$PROJECT_ID" \
  --provider "$PROVIDER" --model "$MODEL" --send-historical-changes \
  --output "$PRIVATE/$RUN_NAME.jsonl"
```

After completing the reference and local runs, combine them into a new folder.

```bash
python -m tests.pr_draft_scoring pack "$PRIVATE/blind" \
  "$PRIVATE/reference.jsonl" "$PRIVATE/local.jsonl"
```

Keep the run files and `coordinator-only.json` private. Inspect the generated content for identifying text before sharing only `review.jsonl` and a copy of `scores.csv` with authorized testers. Treat text as untrusted. The reviewer file includes the numbered evidence, omissions, answer and outcome. A draft reference is its one-based position in the answer. Each tester enters their project user UUID and records zero or one for each applicable measure. For a regression, enter `prediction` or `execution` as the assessment method. Keep rows unchanged when they cannot be scored.

Verify each tester's identity and membership independently. The offline report checks UUIDs against the roster provided by the coordinator. It cannot authenticate a CSV author. After comparing the independent reviews, run the following in a private location.

```bash
python -m tests.pr_draft_scoring report "$PRIVATE/blind/coordinator-only.json" \
  "$PRIVATE/first.csv" "$PRIVATE/second.csv" \
  --tester-id "$TESTER_ONE" --tester-id "$TESTER_TWO"
```

The report counts only agreed observations from at least two testers as measured. It keeps missing, disputed and unavailable observations separate. The bug and injection measures count each PR once per run. A confirmed execution requires execution evidence on every relevant row. Keep the original scores and document the coordinator's decision and rationale separately.

## Decision status

Model acceptance remains pending. The historical inputs have been prepared. No live reference or local outputs, tester judgments or reproduced detections have been collected by this workflow. There is no quality verdict yet.

## Check the mutation budget

Run `python -m tests.pr_pytest_limits` from the backend directory. It inspects the Python patches and matching head text without executing those files. With four changed-line faults per PR, the 30 historical inputs yielded 72 candidates. Sixteen inputs reached the cap, four yielded two candidates each and ten had none. This bounds the comparison work at eight isolated fault runs per proposal. Candidate counts give a workload estimate only. The repeat limits and fault threshold remain provisional until live scoring.

## Evaluate the pytest author

Run `python -m tests.pr_pytest_evaluation` from the backend directory in a checkout with the pinned commits. It counts PRs with at least one eligible Python change using the same source selection as the writer. It makes no model calls. The initial report has no measured pass rate.

Use only cases accepted by independent reviewers on that historical input. For a single author run, keep a private JSONL sheet with one record per case, including every abstention and provider error. Record the run UUID in `run_id`, PR number in `pr`, full pinned revision in `head`, printed prompt version in `prompt`, case UUID in `case_id` and one of `proposed`, `abstained` or `failed` in `outcome`. Only a proposed file may include `checks`, in the same format as the generated test review API. Record only results from the isolated runner, with fault IDs and no logs or code. Retain the source evidence and model settings privately for review.

Run `python -m tests.pr_pytest_evaluation --scores "$PRIVATE/pytest.jsonl"`. The report separates incomplete checks and counts a pass only when all four checks have been measured and passed. Inspect the number of PRs with evidence, abstentions, errors and missing results alongside the measured pass rate. This descriptive report does not authorize release.
