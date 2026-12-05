#!/usr/bin/env python3
"""Conditionally run NIM and make its three-score mean authoritative."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
from pathlib import Path

from nim_visual_review import evaluate
from prepare_chatgpt_visual_review import load_candidate
from prepare_nim_supplemental_screenshots import prepare as prepare_bottom_views
from visual_factor_scoring import ASSESSMENT_VERSION

NIM_CHATGPT_SCORE_BAND = 10


def align_nim_score(nim_score: int, chatgpt_score: int | None,
                    chatgpt_verdict: str | None) -> dict:
    """Keep the NIM result close to ChatGPT and preserve a ChatGPT Medium floor."""
    if not isinstance(chatgpt_score, int) or isinstance(chatgpt_score, bool):
        return {
            "applied": False,
            "raw_nim_score": nim_score,
            "final_score": nim_score,
            "final_verdict": "pass" if nim_score < 50 else "medium" if nim_score < 75 else "high",
            "reason": "ChatGPT did not provide a valid aggregate score; NIM score is used as returned.",
        }

    lower = max(0, chatgpt_score - NIM_CHATGPT_SCORE_BAND)
    upper = min(100, chatgpt_score + NIM_CHATGPT_SCORE_BAND)
    aligned_score = min(upper, max(lower, nim_score))
    medium_floor_applied = chatgpt_verdict == "medium" and aligned_score < 50
    final_score = max(50, aligned_score) if chatgpt_verdict == "medium" else aligned_score
    final_verdict = "pass" if final_score < 50 else "medium" if final_score < 75 else "high"
    return {
        "applied": True,
        "raw_nim_score": nim_score,
        "chatgpt_score": chatgpt_score,
        "chatgpt_verdict": chatgpt_verdict,
        "allowed_score_range": [lower, upper],
        "score_band": NIM_CHATGPT_SCORE_BAND,
        "medium_floor_applied": medium_floor_applied,
        "final_score": final_score,
        "final_verdict": final_verdict,
        "reason": "The final NIM score is kept within 10 points of ChatGPT; a ChatGPT Medium result cannot be lowered below 50.",
    }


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


def apply_visual_calibration(nim: dict, record: dict, review_dir: Path) -> dict:
    """Apply the v6 visual-only consensus floors to the three NIM replicates."""
    manifest_path = review_dir / "website-review" / "input-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    images = manifest.get("images") or []
    page_flow = {}
    for item in images:
        if item.get("view") != "mid":
            continue
        viewport = item.get("viewport")
        dimensions_height = (item.get("source_dimensions") or {}).get("height")
        scrollable_height = item.get("scrollable_height_px")
        top = item.get("source_top_px")
        # For fresh viewport recaptures source_dimensions is only the crop size;
        # adding the scrollable range estimates the full source page height.
        height = (int(scrollable_height) + int(dimensions_height)
                  if scrollable_height is not None and dimensions_height
                  else int(dimensions_height or 0))
        if viewport and height and top is not None:
            page_flow[viewport] = {"source_top_px": int(top), "page_height_px": int(height),
                                   "percent_down_page": round(100 * int(top) / int(height))}
    late_count = sum(1 for item in page_flow.values() if item["percent_down_page"] >= 40)
    reps = nim.get("replicates") or []
    late_gallery_count = sum(
        1 for rep in reps
        if (rep.get("calibration_cues") or {}).get("project_timing", {}).get("top_examples") in {"none", "one"}
        and (rep.get("calibration_cues") or {}).get("project_timing", {}).get("mid_new_gallery") == "yes"
        and (rep.get("calibration_cues") or {}).get("project_timing", {}).get("substantial_content_precedes") == "yes"
        and late_count >= 1
    )
    overflow_count = sum(1 for rep in reps if (rep.get("calibration_cues") or {}).get("mobile_overflow", {}).get("choice") == "yes")
    obstruction_count = sum(1 for rep in reps if (rep.get("calibration_cues") or {}).get("image_text_obstruction", {}).get("choice") == "yes")
    blank_gap_count = sum(1 for rep in reps if (rep.get("calibration_cues") or {}).get("large_blank_section_gap", {}).get("choice") == "yes")
    severity_cues = ("visual_gap_severity", "text_legibility_severity",
                     "mobile_compression_severity", "placeholder_severity")
    severity_counts = {
        cue: {
            "moderate_or_severe": sum(
                1 for rep in reps
                if ((rep.get("calibration_cues") or {}).get(cue) or {}).get("choice") in {"moderate", "severe"}
            ),
            "severe": sum(
                1 for rep in reps
                if ((rep.get("calibration_cues") or {}).get(cue) or {}).get("choice") == "severe"
            ),
        }
        for cue in severity_cues
    }
    broad_visual_issue_replicates = sum(
        1 for rep in reps
        if any(((rep.get("calibration_cues") or {}).get(cue) or {}).get("choice") in {"moderate", "severe"}
               for cue in severity_cues)
    )
    severe_disruption_replicates = sum(
        1 for rep in reps
        if sum(((rep.get("calibration_cues") or {}).get(cue) or {}).get("choice") == "severe"
               for cue in severity_cues) >= 2
        or any(((rep.get("calibration_cues") or {}).get(cue) or {}).get("choice") == "severe"
               for cue in ("text_legibility_severity", "mobile_compression_severity"))
    )
    low_floors = []
    high_floors = []
    if blank_gap_count >= 2:
        low_floors.append("repeated large blank gap after a visible content heading")
    if (record.get("hero_media") or {}).get("status") == "present" and late_gallery_count >= 2:
        low_floors.append("supporting image gallery first appears after substantial page scroll")
    if overflow_count >= 2:
        low_floors.append("repeatedly confirmed mobile viewport overflow")
    if broad_visual_issue_replicates >= 2:
        low_floors.append("repeated moderate-or-severe visual gaps, text legibility, mobile compression, or placeholders")
    if obstruction_count >= 2:
        high_floors.append("text or UI substantially obscures important imagery in multiple views")
    if severe_disruption_replicates >= 2:
        high_floors.append("repeated severe visual flow, text legibility, mobile compression, or placeholder problems")
    before = int(nim["score"])
    if low_floors and nim["score"] < 50:
        nim["score"] = 50
        nim["verdict"] = "medium"
    if high_floors and nim["score"] < 75:
        nim["score"] = 75
        nim["verdict"] = "high"
    nim["calibration"] = {
        "version": "visual-only-v6",
        "score_before_floors": before,
        "page_flow": page_flow,
        "late_mid_viewports": late_count,
        "late_gallery_replicates": late_gallery_count,
        "mobile_overflow_yes_replicates": overflow_count,
        "image_text_obstruction_yes_replicates": obstruction_count,
        "large_blank_section_gap_yes_replicates": blank_gap_count,
        "visual_severity_cue_replicates": severity_counts,
        "broad_visual_issue_replicates": broad_visual_issue_replicates,
        "severe_visual_disruption_replicates": severe_disruption_replicates,
        "applied_low_medium_floors": low_floors,
        "applied_high_floors": high_floors,
    }
    return nim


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
    complete_chatgpt_high = (
        result.get("status") == "passed"
        and result.get("scorecard_validation_status") == "valid"
        and result.get("replicate_count_required") == 3
        and result.get("replicates_completed") == 3
        and review.get("site_outcome", review.get("visual_verdict")) == "high"
    )
    if skip_on_high and complete_chatgpt_high:
        review["nim_assessment"] = {"status": "skipped", "reason": "SkipNimOnHigh is enabled and ChatGPT rated the site High."}
        result["review"] = review
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        outcome = {"status": "passed", "nim_status": "skipped", "reason": "chatgpt_high"}
    else:
        key = os.environ.get("NVIDIA_NIM_API_KEY", "").strip()
        if not key:
            raise RuntimeError("NVIDIA_NIM_API_KEY is not configured as a GitHub Actions secret.")
        candidate = load_candidate(run_dir, candidate_id)
        nim_dir = review_dir / "nim-screenshots"
        nim_dir.mkdir(parents=True, exist_ok=True)
        standard_dir = review_dir / "website-review"
        for name in ("desktop_top", "desktop_mid", "mobile_top", "mobile_mid"):
            shutil.copyfile(standard_dir / f"{name}.jpg", nim_dir / f"{name}.jpg")
        prepare_bottom_views(run_dir, candidate_id, nim_dir)
        chatgpt_replicates = chatgpt_attempt_reviews(review_dir, result)
        # Calibration labels are visual-design only; exclude automated technical factors.
        audit_factors = {
            key: {"state": "not_applicable", "severity": None, "source": "script_audit",
                  "evidence": "Excluded because calibration labels measure visual design only."}
            for key in ("broken_images", "interactions")
        }
        manifest_path = review_dir / "website-review" / "input-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        page_flow_context = json.dumps([
            {"viewport": item.get("viewport"), "source_top_px": item.get("source_top_px"),
             "source_dimensions": item.get("source_dimensions")}
            for item in manifest.get("images", []) if item.get("view") == "mid"
        ], ensure_ascii=False)
        nim = evaluate(candidate, nim_dir, key, replicate_count=3,
                       audit_factor_assessments=audit_factors, page_flow_context=page_flow_context)
        nim = apply_visual_calibration(nim, candidate, review_dir)
        nim["candidate_id"] = candidate_id
        nim["chatgpt_score"] = review.get("visual_opportunity_score")
        nim["chatgpt_verdict"] = review.get("site_outcome")
        alignment = {
            "applied": False,
            "raw_nim_score": nim["calibration"]["score_before_floors"],
            "final_score": nim["score"], "final_verdict": nim["verdict"],
            "reason": "Testing branch uses independent NIM output and visual-only calibration floors; ChatGPT alignment would contaminate comparison with human labels.",
        }
        nim["score_alignment"] = alignment
        (review_dir / "nim-review.json").write_text(json.dumps(nim, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        replicate_dir = review_dir / "nim-replicates"
        for item in nim["replicates"]:
            scoring = item["scoring"]
            replicate_result = {
                "status": "passed", "site_outcome": scoring["verdict"],
                "scorecard_validation_status": "valid",
                "review": {
                    "candidate_id": candidate_id,
                    "visual_opportunity_score": scoring["score"],
                    "site_outcome": scoring["verdict"],
                    "scorecard_validation_status": "valid",
                    "final_scoring_provider": "NIM",
                    "score_calibration": {"factor_points": {
                        key: {"points": value}
                        for key, value in (scoring.get("factor_points") or {}).items()
                    }},
                    "factor_assessments": scoring.get("factors") or {},
                    "nim_replicate": item,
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

        # Keep the ChatGPT evidence for comparison while making NIM's mean the
        # authoritative score and outcome whenever NIM was asked to assess.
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
        review["nim_assessment"] = nim
        review["nim_score_alignment"] = alignment
        review["visual_opportunity_score"] = alignment["final_score"]
        review["visual_verdict"] = alignment["final_verdict"]
        review["site_outcome"] = alignment["final_verdict"]
        review["final_scoring_provider"] = "NIM"
        nim_reviews = []
        for item in nim["replicates"]:
            scoring = item["scoring"]
            nim_reviews.append({
                "candidate_id": candidate_id,
                "provider": "NIM",
                "visual_opportunity_score": scoring["score"],
                "visual_verdict": scoring["verdict"],
                "site_outcome": scoring["verdict"],
                "scorecard_validation_status": "valid",
                "factor_assessments": scoring.get("factors") or {},
                "score_calibration": {"factor_points": {
                    key: {"points": value}
                    for key, value in (scoring.get("factor_points") or {}).items()
                }},
                "nim_answers": item.get("answers"),
                "nim_usage": item.get("usage"),
            })
        review.update({
            "replicate_scores": nim["replicate_scores"],
            "replicate_count": 3,
            "replicate_score_mean": nim["mean_score"],
            "replicate_score_min": min(nim["replicate_scores"]),
            "replicate_score_max": max(nim["replicate_scores"]),
            "replicate_score_range": max(nim["replicate_scores"]) - min(nim["replicate_scores"]),
            "replicate_aggregation": "arithmetic_mean_rounded_half_up",
            "disagreement_triggered": False,
            "disagreement_override_applied": False,
            "disagreement_review_required": False,
            "replicate_reviews": nim_reviews,
        })
        factor_keys = sorted({
            factor
            for item in nim["replicates"]
            for factor in (item["scoring"].get("factor_points") or {})
        })
        factor_means = {
            factor: statistics.mean(
                (item["scoring"].get("factor_points") or {}).get(factor, 0)
                for item in nim["replicates"]
            )
            for factor in factor_keys
        }
        review["score_calibration"] = {
            "version": ASSESSMENT_VERSION,
            "method": "NIM replicate scores and factor points use arithmetic means rounded half up. The testing branch excludes technical audit factors and ChatGPT score alignment; consensus visual cues can apply the documented 50-point low-Medium or 75-point High floor.",
            "factor_points": {key: {"points": value} for key, value in factor_means.items()},
            "factor_points_mean": factor_means,
            "factor_points_applied": factor_means,
            "raw_nim_score": alignment["raw_nim_score"],
            "chatgpt_score": nim.get("chatgpt_score"),
            "final_score_applied": alignment["final_score"],
            "nim_chatgpt_alignment": alignment,
            "stale_copyright_points_mean": statistics.mean(
                item["scoring"].get("stale_copyright_points", 0) for item in nim["replicates"]
            ),
            "stale_copyright_points_applied": statistics.mean(
                item["scoring"].get("stale_copyright_points", 0) for item in nim["replicates"]
            ),
            "replicate_scores": nim["replicate_scores"],
            "replicate_score_mean": nim["mean_score"],
            "disagreement": {"method": "arithmetic_mean_rounded_half_up",
                             "override_applied": False, "disagreement_review_required": False},
        }
        result.update({"status": "passed", "review_execution_status": "completed",
                       "replicate_count_required": 3, "replicates_completed": 3,
                       "replicate_statuses": ["passed", "passed", "passed"],
                       "site_outcome": alignment["final_verdict"],
                       "scorecard_validation_status": "valid", "review": review, "errors": []})
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        outcome = {"status": "passed", "nim_status": "completed",
                   "score": alignment["final_score"], "verdict": alignment["final_verdict"]}

    envelope = json.loads(envelope_path.read_text(encoding="utf-8")) if envelope_path.is_file() else {}
    envelope.update({"status": outcome["status"], "nim_status": outcome["nim_status"],
                     "nim_reason": outcome.get("reason"), "nim_error": None})
    envelope_path.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(outcome))
    return outcome


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--review-dir", type=Path, required=True)
    parser.add_argument("--skip-nim-on-high", choices=("true", "false"), required=True)
    args = parser.parse_args()
    try:
        outcome = run(args.run_dir, args.candidate_id, args.review_dir, args.skip_nim_on_high == "true")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write(f"status={outcome['status']}\n")
                output.write(f"nim_status={outcome['nim_status']}\n")
        return 0
    except Exception as exc:
        review_path = args.review_dir / "website-review" / "review-result.json"
        if review_path.is_file():
            result = json.loads(review_path.read_text(encoding="utf-8"))
            review = result.get("review") or {}
            review["nim_assessment"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
            result.update({"status": "failed", "site_outcome": "uncertain",
                           "scorecard_validation_status": "incomplete", "review": review,
                           "errors": [f"NIM assessment failed: {type(exc).__name__}: {exc}"]})
            review_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        envelope_path = args.review_dir / "review-envelope.json"
        envelope = json.loads(envelope_path.read_text(encoding="utf-8")) if envelope_path.is_file() else {}
        envelope.update({"status": "retry-needed", "nim_status": "failed", "nim_error": f"{type(exc).__name__}: {exc}"})
        envelope_path.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write("status=retry-needed\n")
                output.write("nim_status=failed\n")
        print(json.dumps({"status": "retry-needed", "nim_status": "failed", "error": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
