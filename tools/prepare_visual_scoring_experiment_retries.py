#!/usr/bin/env python3
"""Plan one bounded fresh-job retry for eligible missing experiment replicates."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


SLOTS = (1, 2, 3)
TERMINAL_STATUSES = {"blocked_sign_in"}


def plan_retries(results_dir: Path) -> dict:
    include = []
    terminal = []
    incomplete = []
    files = sorted(results_dir.rglob("condition-result.json"))
    for path in files:
        row = json.loads(path.read_text(encoding="utf-8"))
        replicates = row.get("replicates", [])
        valid_slots = {
            item.get("replicate") for item in replicates
            if item.get("status") == "passed"
            and item.get("scorecard_validation_status") == "valid"
            and isinstance(item.get("score"), int)
            and not isinstance(item.get("score"), bool)
        }
        missing = [slot for slot in SLOTS if slot not in valid_slots]
        if not missing:
            continue
        incomplete.append({"site_id": row["site_id"], "condition": row["condition"],
                           "missing_slots": missing})

        sign_in_gate = any(
            item.get("status") in TERMINAL_STATUSES
            or item.get("failure_class") == "authentication_required"
            for item in replicates
        )
        if sign_in_gate:
            terminal.append({"site_id": row["site_id"], "condition": row["condition"],
                             "reason": "authentication_required", "missing_slots": missing})
            continue

        eligible = any(item.get("retryable") is True for item in replicates)
        if not eligible:
            reason = ("composer_unavailable" if any(
                item.get("status") == "composer_unavailable" for item in replicates
            ) else "no_retryable_failure")
            terminal.append({"site_id": row["site_id"], "condition": row["condition"],
                             "reason": reason, "missing_slots": missing})
            continue

        include.append({"site_id": row["site_id"], "condition": row["condition"],
                        "replicate_indices": ",".join(map(str, missing))})

    return {"condition_results": len(files), "incomplete_groups": len(incomplete),
            "queued_retries": include, "terminal_groups": terminal}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, required=True)
    parser.add_argument("--github-output", type=Path, required=True)
    parser.add_argument("--summary-output", type=Path, required=True)
    args = parser.parse_args()

    summary = plan_retries(args.results_dir)
    include = summary["queued_retries"]
    matrix = {"include": include or [{"site_id": "none", "condition": "baseline_4",
                                     "replicate_indices": "1"}]}
    with args.github_output.open("a", encoding="utf-8") as output:
        output.write("has_retries=" + ("true" if include else "false") + "\n")
        output.write("matrix=" + json.dumps(matrix, separators=(",", ":")) + "\n")

    lines = ["## Retry plan", "", "Only missing replicate slots are eligible. Valid scorecards stay in the merged result.", "",
             f"- Incomplete groups: **{summary['incomplete_groups']}**",
             f"- Fresh-job retries queued: **{len(include)}**",
             f"- Groups stopped without retry: **{len(summary['terminal_groups'])}**", ""]
    if include:
        lines.extend(["| Site ID | Condition | Missing slots |", "|---|---|---|"])
        lines.extend(f"| `{item['site_id']}` | `{item['condition']}` | {item['replicate_indices']} |"
                     for item in include)
    if summary["terminal_groups"]:
        lines.extend(["", "### Stopped groups", "", "| Site ID | Condition | Reason | Missing slots |",
                      "|---|---|---|---|"])
        lines.extend(f"| `{item['site_id']}` | `{item['condition']}` | `{item['reason']}` | "
                     f"{','.join(map(str, item['missing_slots']))} |"
                     for item in summary["terminal_groups"])
    args.summary_output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
