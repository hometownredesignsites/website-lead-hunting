# ChatGPT visual scoring experiment

This branch runs a controlled pilot against nine websites already reviewed by a person: three High, three Medium, and three Pass. The site list uses anonymized IDs; the human-label map stays outside the public repository and is not included in prompts or Actions artifacts.

## Conditions

Each site is captured once as desktop and mobile full-page screenshots. The preparation step makes the four standard views (desktop/mobile top and mid) plus distinct desktop/mobile lower-page crops. Every condition uses the same captures and three fresh, isolated ChatGPT browser contexts.

| Condition | Views | Prompt |
|---|---:|---|
| `baseline_4` | 4 | Current production instructions |
| `baseline_6` | 6 | Current instructions plus lower-view descriptions |
| `rubric_4` | 4 | Production instructions plus concrete layout, readability, and freshness cues |
| `rubric_6` | 6 | Same strengthened rubric with lower views |
| `fewshot_4` | 4 | Strengthened rubric plus three generic cue-to-rating examples |
| `fewshot_6` | 6 | Same examples with lower views |

The crossed conditions let us estimate the screenshot-count effect, prompt-guidance effect, few-shot effect, and whether more screenshots change those prompt effects. The examples are generic demonstrations of the rubric, not examples copied from the nine evaluation sites. They do not test leave-one-site-out learning from real labeled exemplars.

All conditions retain the same Python factor scorer and replicate aggregation rule. Every valid response must confirm the expected image attachments and pass the same factor scorecard validator. Results include all replicate scores, factor evidence, score ranges, and aggregate selection details. Incomplete groups remain marked incomplete.

## Run and review

Pushing this branch starts **ChatGPT visual scoring experiment**. It first tries one synthetic image upload without sending a prompt; if guest upload is blocked, the workflow stops before capturing the cohort or launching scoring jobs. If preflight succeeds, it captures the sites once, then runs six site-condition groups per site, with three ChatGPT replicates per group: up to 162 model calls. The review matrix uses at most two concurrent site-condition jobs, matching the regular visual workflow's parallelism. GitHub Actions artifacts retain screenshots and raw responses for seven days.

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
