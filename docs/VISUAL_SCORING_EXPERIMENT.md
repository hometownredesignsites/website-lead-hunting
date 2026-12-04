# ChatGPT visual scoring experiment

This branch runs a controlled pilot against nine websites already reviewed by a person: three High, three Medium, and three Pass. The site list uses anonymized IDs; the human-label map stays outside the public repository and is not included in prompts or Actions artifacts.

## Conditions

Each site is captured once as desktop and mobile full-page screenshots. The four-view conditions run for all nine sites. The six-view conditions run only where both desktop and mobile lower-page crops add distinct content; short mobile pages without a scrollable lower view remain in the four-view cohort and are listed as six-view exclusions in the capture manifest. This keeps duplicated screenshots from masquerading as additional evidence. Every condition uses the same saved captures and three fresh, isolated ChatGPT browser contexts.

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

Pushing this branch starts **ChatGPT visual scoring experiment**. It first tries one synthetic image upload without sending a prompt; if guest upload is blocked, the workflow stops before scoring. If preflight succeeds, it captures the cohort once, then runs baseline, rubric, and few-shot four-view conditions for all nine sites, plus the corresponding six-view conditions where distinct lower views exist. Each site-condition has three ChatGPT replicates; the expected matrix is smaller than the full 162-call Cartesian design when a page has no distinct mobile lower view. The review matrix uses at most two concurrent site-condition jobs. GitHub Actions artifacts retain screenshots and raw responses for seven days.

Human labels are kept in a local file and joined only after downloading the results. Do not add human labels to this public branch or the prompt. Compare exact labels and per-class confusion counts for all six conditions; report incomplete groups separately. The nine-site cohort is a small exploratory sample, not a statistically reliable estimate of general performance.

After downloading and extracting `scoring-experiment-summary-<run-id>`, calculate the private comparison locally:

```powershell
python tools/summarize_visual_scoring_experiment.py `
  --results-dir .\downloaded-results `
  --labels-csv C:\path\to\local\visual_scoring_experiment_labels.csv `
  --output .\private-results\visual-scoring-experiment-summary.json
```

The report includes exact accuracy, per-class precision/recall, confusion counts, paired 4-vs-6 correctness changes, and each replicate range and aggregation method. Keep both the label map and joined report outside this public repository.

The GitHub Actions runner uses the repository's anonymous ChatGPT browser flow. If guest screenshot upload is unavailable there, the job artifacts will show the missing upload confirmations; a green workflow alone does not mean every condition completed.
