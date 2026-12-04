#!/usr/bin/env python3
"""Join downloaded experiment scorecards to a local-only human-label map."""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path


BANDS = ("high", "medium", "pass")


def label_for(score: int) -> str:
    return "high" if score >= 75 else "medium" if score >= 50 else "pass"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, required=True,
                        help="Extracted scoring-experiment-summary artifact")
    parser.add_argument("--labels-csv", type=Path, required=True,
                        help="Local-only CSV with site_id,human_label; never add this file to Git")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    with args.labels_csv.open(encoding="utf-8-sig", newline="") as handle:
        labels = {row["site_id"]: row["human_label"].strip().lower()
                  for row in csv.DictReader(handle)}
    if any(label not in BANDS for label in labels.values()):
        parser.error("human labels must be high, medium, or pass")

    rows = []
    for path in args.results_dir.rglob("condition-result.json"):
        result = json.loads(path.read_text(encoding="utf-8"))
        site_id = result.get("site_id")
        aggregate = result.get("aggregate") or {}
        score = aggregate.get("score")
        prediction = label_for(score) if isinstance(score, int) and not isinstance(score, bool) else None
        rows.append({"site_id": site_id, "condition": result.get("condition"),
                     "human_label": labels.get(site_id), "predicted_label": prediction,
                     "score": score, "replicates_valid": result.get("replicates_valid"),
                     "score_range": aggregate.get("range"),
                     "aggregation_method": aggregate.get("method"),
                     "correct": prediction == labels.get(site_id) if prediction else None})

    by_condition = defaultdict(list)
    for row in rows:
        by_condition[row["condition"]].append(row)
    summary = {"total_site_condition_groups": len(rows), "conditions": {}}
    for condition, group in sorted(by_condition.items()):
        evaluated = [row for row in group if row["human_label"] and row["predicted_label"]]
        confusion = {truth: {pred: 0 for pred in BANDS} for truth in BANDS}
        for row in evaluated:
            confusion[row["human_label"]][row["predicted_label"]] += 1
        per_class = {}
        for truth in BANDS:
            support = sum(confusion[truth].values())
            predicted = sum(confusion[actual][truth] for actual in BANDS)
            per_class[truth] = {"correct": confusion[truth][truth], "support": support,
                                "recall": round(confusion[truth][truth] / support, 4) if support else None,
                                "precision": round(confusion[truth][truth] / predicted, 4) if predicted else None}
        summary["conditions"][condition] = {
            "evaluated": len(evaluated), "incomplete": len(group) - len(evaluated),
            "exact_matches": sum(row["correct"] is True for row in evaluated),
            "accuracy": round(sum(row["correct"] is True for row in evaluated) / len(evaluated), 4) if evaluated else None,
            "balanced_accuracy": round(sum(per_class[label]["recall"] for label in BANDS) / len(BANDS), 4)
            if all(per_class[label]["recall"] is not None for label in BANDS) else None,
            "per_class": per_class, "confusion": confusion,
        }
    summary["paired_screenshot_effects"] = {}
    for prompt in ("baseline", "rubric", "fewshot"):
        four = {row["site_id"]: row for row in rows if row["condition"] == f"{prompt}_4"}
        six = {row["site_id"]: row for row in rows if row["condition"] == f"{prompt}_6"}
        shared = [site for site in set(four) & set(six)
                  if isinstance(four[site]["correct"], bool) and isinstance(six[site]["correct"], bool)]
        paired_support = {label: sum(four[site]["human_label"] == label for site in shared)
                          for label in BANDS}
        summary["paired_screenshot_effects"][prompt] = {
            "paired_complete_sites": len(shared),
            "paired_human_label_support": paired_support,
            "four_correct_six_wrong": sum(four[s]["correct"] is True and six[s]["correct"] is False for s in shared),
            "four_wrong_six_correct": sum(four[s]["correct"] is False and six[s]["correct"] is True for s in shared),
            "same_correctness": sum(four[s]["correct"] == six[s]["correct"] for s in shared),
        }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({"summary": summary, "site_results": rows}, indent=2) + "\n",
                           encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
