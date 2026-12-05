# ChatGPT visual scoring experiment

This branch runs a controlled pilot against nine websites already reviewed by a person: three High, three Medium, and three Pass. The site list uses anonymized IDs; the human-label map stays outside the public repository and is not included in prompts or Actions artifacts.

## Conditions

Each site is captured once as desktop and mobile full-page screenshots. The four-view conditions run for all nine sites. The six-view conditions run only where both desktop and mobile lower-page crops add distinct content; short mobile pages without a scrollable lower view remain in the four-view cohort and are listed as six-view exclusions in the capture manifest. This keeps duplicated screenshots from masquerading as additional evidence. Every condition uses the same saved captures in a fresh, isolated ChatGPT browser context, with a new chat for each replicate.

| Condition | Views | Prompt |
|---|---:|---|
| `baseline_4` | 4 | Current production instructions |
| `baseline_6` | 6 | Current instructions plus lower-view descriptions |
| `rubric_4` | 4 | Production instructions plus concrete layout, readability, and freshness cues |
| `rubric_6` | 6 | Same strengthened rubric with lower views |
| `fewshot_4` | 4 | Strengthened rubric plus three generic cue-to-rating examples |
| `fewshot_6` | 6 | Same examples with lower views |

The crossed conditions let us estimate prompt-guidance effects across all nine sites and screenshot-count effects on the subset with distinct lower views. The paired 4-vs-6 comparison uses only sites with complete results in both arms; per-class support is reported so the reduced cohort is visible. The examples are generic demonstrations of the rubric, not examples copied from the nine evaluation sites. They do not test leave-one-site-out learning from real labeled exemplars.

All conditions retain the same Python factor scorer and replicate aggregation rule. Every valid response must confirm the expected image attachments and pass the same factor scorecard validator. Results include all replicate scores, factor evidence, score ranges, and aggregate selection details. Incomplete groups remain marked incomplete.

## Run and review

Pushing this branch normally starts a bounded reliability pilot: one High, one Medium, and one Pass site (`site-01`, `site-03`, `site-04`) under `baseline_4`, at one site-condition job at a time. The pilot requires three valid scorecards for each group. Put `[full-experiment]` in a commit message to opt into the full nine-site matrix from this branch; this marker is useful because the workflow is not present on the repository's default branch, so GitHub may not show its manual **Run workflow** control. When dispatch is available, choose `balanced` with `all` for the three-site comparison or `all` with `all` for the full nine-site matrix. The full run captures the eligible cohort once, then sends site evidence through baseline, rubric, and few-shot four-view conditions, plus six-view conditions where distinct lower views exist. Six page views are packed into four labeled image attachments, staying within the guest uploader limit. Each site-condition has three ChatGPT replicates; the maximum matrix is 54 site-condition groups (162 replicates), with fewer six-view groups if a site has no distinct mobile lower view. GitHub Actions artifacts retain screenshots and raw responses for seven days.

The scoring job uploads diagnostics even when the replicate command fails, then reports a failed job unless all requested replicates validate. Incomplete condition groups are also failed during final validation. A delayed fresh-job retry is queued only for missing slots marked retryable; a sign-in gate is terminal. Composer, transient UI/upload, and invalid-scorecard failures receive bounded fresh-chat attempts and at most one delayed retry after a short backoff. The merge keeps valid scorecards already produced and only fills missing slots. The final artifact and workflow summary include per-replicate status and failure-class counts.

Human labels are kept in a local file and joined only after downloading the results. Do not add human labels to this public branch or the prompt. Compare exact labels and per-class confusion counts for all six conditions; report incomplete groups separately. The nine-site cohort is a small exploratory sample, not a statistically reliable estimate of general performance.

After downloading and extracting `scoring-experiment-summary-<run-id>`, calculate the private comparison locally:

```powershell
python tools/summarize_visual_scoring_experiment.py `
  --results-dir .\downloaded-results `
  --labels-csv C:\path\to\local\visual_scoring_experiment_labels.csv `
  --output .\private-results\visual-scoring-experiment-summary.json
```

The report includes exact accuracy, per-class precision/recall, confusion counts, paired 4-vs-6 correctness changes, and each replicate range and aggregation method. Keep both the label map and joined report outside this public repository.

The GitHub Actions runner uses the repository's anonymous ChatGPT browser flow. Each real review records image upload confirmations and replicate validity; a green workflow alone does not mean every condition completed.
