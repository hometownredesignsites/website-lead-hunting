#!/usr/bin/env python3
"""Conditionally run Jev and make its three-score mean authoritative."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
from pathlib import Path

from jev_visual_review import evaluate
from prepare_chatgpt_visual_review import load_candidate
from prepare_jev_supplemental_screenshots import prepare as prepare_bottom_views
from visual_factor_scoring import ASSESSMENT_VERSION


def chatgpt_attempt_reviews(review_dir: Path, result: dict) -> list[dict]:
    review = result.get("review")
    if isinstance(review, dict) and review.get("scorecard_validation_status") == "valid":
        return review.get("replicate_reviews") or [review]
    attempts_dir = review_dir / "attempts"
    reviews = []
    for result_path in sorted(attempts_dir.glob("*/review-result.json")):
        try:
            attempt = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        review = attempt.get("review") if isinstance(attempt, dict) else None
        if (isinstance(attempt, dict) and attempt.get("status") == "passed"
                and isinstance(review, dict)
                and review.get("scorecard_validation_status") == "valid"):
            try:
                replicate = int(result_path.parent.name)
            except ValueError:
                replicate = len(reviews) + 1
            reviews.append({"replicate": replicate, **review})
    return reviews


def run(run_dir: Path, candidate_id: str, review_dir: Path, skip_on_high: bool) -> dict:
    result_path = review_dir / "website-review" / "review-result.json"
    envelope_path = review_dir / "review-envelope.json"
    result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.is_file() else {
        "status": "failed", "site_outcome": "uncertain",
        "review_execution_status": "incomplete", "scorecard_validation_status": "incomplete",
        "replicate_count_required": 3, "replicates_completed": 0,
        "errors": ["ChatGPT did not produce a complete three-replicate scorecard."],
    }
    review = result.get("review") if isinstance(result.get("review"), dict) else {}
    if skip_on_high and review.get("site_outcome", review.get("visual_verdict")) == "high":
        review["jev_assessment"] = {"status": "skipped", "reason": "SkipJevOnHigh is enabled and ChatGPT rated the site High."}
        result["review"] = review
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        outcome = {"status": "passed", "jev_status": "skipped", "reason": "chatgpt_high"}
    else:
        key = os.environ.get("JEVMODEL_API_KEY", "").strip()
        if not key:
            raise RuntimeError("JEVMODEL_API_KEY is not configured as a GitHub Actions secret.")
        candidate = load_candidate(run_dir, candidate_id)
        jev_dir = review_dir / "jev-screenshots"
        jev_dir.mkdir(parents=True, exist_ok=True)
        standard_dir = review_dir / "website-review"
        for name in ("desktop_top", "desktop_mid", "mobile_top", "mobile_mid"):
            shutil.copyfile(standard_dir / f"{name}.jpg", jev_dir / f"{name}.jpg")
        prepare_bottom_views(run_dir, candidate_id, jev_dir)
        chatgpt_replicates = chatgpt_attempt_reviews(review_dir, result)
        audit_factors = (chatgpt_replicates[0].get("factor_assessments")
                         if chatgpt_replicates else
                         (review.get("factor_assessments")))
        jev = evaluate(candidate, jev_dir, key, replicate_count=3,
                       audit_factor_assessments=audit_factors)
        jev["candidate_id"] = candidate_id
        jev["chatgpt_score"] = review.get("visual_opportunity_score")
        jev["chatgpt_verdict"] = review.get("site_outcome")
        (review_dir / "jev-review.json").write_text(json.dumps(jev, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        replicate_dir = review_dir / "jev-replicates"
        for item in jev["replicates"]:
            scoring = item["scoring"]
            replicate_result = {
                "status": "passed", "site_outcome": scoring["verdict"],
                "scorecard_validation_status": "valid",
                "review": {
                    "candidate_id": candidate_id,
                    "visual_opportunity_score": scoring["score"],
                    "site_outcome": scoring["verdict"],
                    "scorecard_validation_status": "valid",
                    "final_scoring_provider": "Jev",
                    "score_calibration": {"factor_points": {
                        key: {"points": value}
                        for key, value in (scoring.get("factor_points") or {}).items()
                    }},
                    "factor_assessments": scoring.get("factors") or {},
                    "jev_replicate": item,
                },
            }
            item_dir = replicate_dir / str(item["replicate"])
            item_dir.mkdir(parents=True, exist_ok=True)
            (item_dir / "review-result.json").write_text(
                json.dumps(replicate_result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            (item_dir / "attempt-status.json").write_text(
                json.dumps({"status": "passed", "retryable": False}, indent=2) + "\n", encoding="utf-8"
            )

        # Keep the ChatGPT evidence for comparison while making Jev's mean the
        # authoritative score and outcome whenever Jev was asked to assess.
        review["chatgpt_aggregate"] = {
            "status": result.get("status"),
            "visual_opportunity_score": review.get("visual_opportunity_score"),
            "site_outcome": review.get("site_outcome"),
            "replicate_scores": review.get("replicate_scores"),
            "replicate_reviews": review.get("replicate_reviews"),
            "replicate_count_required": result.get("replicate_count_required", 3),
            "replicates_completed": result.get("replicates_completed"),
            "replicate_statuses": result.get("replicate_statuses"),
            "successful_partial_replicates": [
                {"replicate": item.get("replicate"),
                 "visual_opportunity_score": item.get("visual_opportunity_score"),
                 "visual_verdict": item.get("visual_verdict", item.get("site_outcome"))}
                for item in chatgpt_replicates
            ] if result.get("status") != "passed" else [],
        }
        review["candidate_id"] = candidate_id
        review["jev_assessment"] = jev
        review["visual_opportunity_score"] = jev["score"]
        review["visual_verdict"] = jev["verdict"]
        review["site_outcome"] = jev["verdict"]
        review["final_scoring_provider"] = "Jev"
        jev_reviews = []
        for item in jev["replicates"]:
            scoring = item["scoring"]
            jev_reviews.append({
                "candidate_id": candidate_id,
                "provider": "Jev",
                "visual_opportunity_score": scoring["score"],
                "visual_verdict": scoring["verdict"],
                "site_outcome": scoring["verdict"],
                "scorecard_validation_status": "valid",
                "factor_assessments": scoring.get("factors") or {},
                "score_calibration": {"factor_points": {
                    key: {"points": value}
                    for key, value in (scoring.get("factor_points") or {}).items()
                }},
                "jev_answers": item.get("answers"),
                "jev_usage": item.get("usage"),
            })
        review.update({
            "replicate_scores": jev["replicate_scores"],
            "replicate_count": 3,
            "replicate_score_mean": jev["mean_score"],
            "replicate_score_min": min(jev["replicate_scores"]),
            "replicate_score_max": max(jev["replicate_scores"]),
            "replicate_score_range": max(jev["replicate_scores"]) - min(jev["replicate_scores"]),
            "replicate_aggregation": "arithmetic_mean_rounded_half_up",
            "disagreement_triggered": False,
            "disagreement_override_applied": False,
            "disagreement_review_required": False,
            "replicate_reviews": jev_reviews,
        })
        factor_keys = sorted({
            factor
            for item in jev["replicates"]
            for factor in (item["scoring"].get("factor_points") or {})
        })
        factor_means = {
            factor: statistics.mean(
                (item["scoring"].get("factor_points") or {}).get(factor, 0)
                for item in jev["replicates"]
            )
            for factor in factor_keys
        }
        review["score_calibration"] = {
            "version": ASSESSMENT_VERSION,
            "method": "Jev replicate scores and factor points use arithmetic means rounded half up; no disagreement override is applied.",
            "factor_points": {key: {"points": value} for key, value in factor_means.items()},
            "factor_points_mean": factor_means,
            "factor_points_applied": factor_means,
            "stale_copyright_points_mean": statistics.mean(
                item["scoring"].get("stale_copyright_points", 0) for item in jev["replicates"]
            ),
            "stale_copyright_points_applied": statistics.mean(
                item["scoring"].get("stale_copyright_points", 0) for item in jev["replicates"]
            ),
            "replicate_scores": jev["replicate_scores"],
            "replicate_score_mean": jev["mean_score"],
            "disagreement": {"method": "arithmetic_mean_rounded_half_up",
                             "override_applied": False, "disagreement_review_required": False},
        }
        result.update({"status": "passed", "review_execution_status": "completed",
                       "replicate_count_required": 3, "replicates_completed": 3,
                       "replicate_statuses": ["passed", "passed", "passed"],
                       "site_outcome": jev["verdict"],
                       "scorecard_validation_status": "valid", "review": review, "errors": []})
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        outcome = {"status": "passed", "jev_status": "completed", "score": jev["score"], "verdict": jev["verdict"]}

    envelope = json.loads(envelope_path.read_text(encoding="utf-8")) if envelope_path.is_file() else {}
    envelope.update({"status": outcome["status"], "jev_status": outcome["jev_status"],
                     "jev_reason": outcome.get("reason"), "jev_error": None})
    envelope_path.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(outcome))
    return outcome


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--review-dir", type=Path, required=True)
    parser.add_argument("--skip-jev-on-high", choices=("true", "false"), required=True)
    args = parser.parse_args()
    try:
        outcome = run(args.run_dir, args.candidate_id, args.review_dir, args.skip_jev_on_high == "true")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write(f"status={outcome['status']}\n")
                output.write(f"jev_status={outcome['jev_status']}\n")
        return 0
    except Exception as exc:
        review_path = args.review_dir / "website-review" / "review-result.json"
        if review_path.is_file():
            result = json.loads(review_path.read_text(encoding="utf-8"))
            review = result.get("review") or {}
            review["jev_assessment"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
            result.update({"status": "failed", "site_outcome": "uncertain",
                           "scorecard_validation_status": "incomplete", "review": review,
                           "errors": [f"Jev assessment failed: {type(exc).__name__}: {exc}"]})
            review_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        envelope_path = args.review_dir / "review-envelope.json"
        envelope = json.loads(envelope_path.read_text(encoding="utf-8")) if envelope_path.is_file() else {}
        envelope.update({"status": "retry-needed", "jev_status": "failed", "jev_error": f"{type(exc).__name__}: {exc}"})
        envelope_path.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write("status=retry-needed\n")
                output.write("jev_status=failed\n")
        print(json.dumps({"status": "retry-needed", "jev_status": "failed", "error": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
