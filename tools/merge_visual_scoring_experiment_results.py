#!/usr/bin/env python3
"""Merge initial and delayed retry scorecards, then enforce three valid slots."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from visual_replicate_aggregation import choose_aggregate_score


def read_result(root: Path) -> dict | None:
    path = root / "condition-result.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def valid_scorecard(root: Path, replicate: int, row: dict) -> dict | None:
    if row.get("status") != "passed":
        return None
    replicate_dir = root / f"replicate-{replicate}"
    result_path = replicate_dir / "review-result.json"
    if not result_path.is_file():
        return None
    parsed = json.loads(result_path.read_text(encoding="utf-8"))
    review = parsed.get("review") or {}
    if parsed.get("status") != "passed" or not isinstance(review.get("visual_opportunity_score"), int):
        return None
    return {**row, "review": review, "confirmed_uploaded_images": parsed.get("confirmed_uploaded_images", [])}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--initial-dir", type=Path, required=True)
    parser.add_argument("--retry-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--condition", required=True)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    sources = [("initial", args.initial_dir, read_result(args.initial_dir)),
               ("delayed_retry", args.retry_dir, read_result(args.retry_dir))]
    by_slot: dict[int, dict] = {}
    attempts: dict[str, list[dict]] = {}
    for source_name, root, summary in sources:
        if not summary:
            continue
        for row in summary.get("replicates", []):
            slot = row.get("replicate")
            if slot not in (1, 2, 3):
                continue
            attempts.setdefault(str(slot), []).append({"source": source_name, **row})
            scorecard = valid_scorecard(root, slot, row)
            if scorecard and slot not in by_slot:
                by_slot[slot] = {"source": source_name, **scorecard}

    reviews = [by_slot[index]["review"] for index in sorted(by_slot)]
    aggregate = choose_aggregate_score(reviews) if len(by_slot) == 3 else None
    result = {
        "site_id": args.site_id,
        "condition": args.condition,
        "replicates_expected": 3,
        "replicates_valid": len(by_slot),
        "valid_replicate_slots": sorted(by_slot),
        "replicates": [by_slot[index] if index in by_slot else {
            "replicate": index,
            "status": "failed",
            "attempts": attempts.get(str(index), []),
        } for index in (1, 2, 3)],
        "aggregate": aggregate,
        "status": "complete" if len(by_slot) == 3 else "incomplete",
        "retry_attempted": bool(read_result(args.retry_dir)),
        "human_label_included": False,
    }
    out = args.output_dir / "condition-result.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"site_id": args.site_id, "condition": args.condition,
                      "valid_replicates": len(by_slot), "aggregate": aggregate,
                      "status": result["status"]}, indent=2))
    return 0 if len(by_slot) == 3 else 1


if __name__ == "__main__":
    raise SystemExit(main())
