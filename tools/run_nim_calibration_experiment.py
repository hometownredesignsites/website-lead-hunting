#!/usr/bin/env python3
"""Run blinded NIM v9 calibration cohorts from private screenshot inputs."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

import nim_visual_cue_calibration_v9 as v9
import nim_visual_review


BASE_VIEWS = ("desktop_top", "desktop_mid", "mobile_top", "mobile_mid")
SIX_VIEWS = ("desktop_top", "desktop_mid", "desktop_lower", "mobile_top", "mobile_mid", "mobile_lower")


def page_flow_context(manifest: dict) -> str:
    mid = {item.get("viewport"): item for item in manifest.get("images", []) if item.get("view") == "mid"}
    summary = {}
    for viewport in ("desktop", "mobile"):
        item = mid.get(viewport) or {}
        dimensions = item.get("source_dimensions") or {}
        height = dimensions.get("height", 0) if isinstance(dimensions, dict) else 0
        top = int(item.get("source_top_px") or 0)
        scrollable = item.get("scrollable_height_px")
        if str(item.get("crop") or "").startswith("fresh browser viewport") and scrollable and height:
            height = int(scrollable) + int(height)
        summary[viewport] = {"mid_capture_starts_at_px": top, "full_page_height_px": height,
                             "percent_down_page": round(100 * top / height) if height else None}
    return str(summary)


def apply_v9_floors(result: dict, manifest: dict) -> dict:
    reps = result.get("replicates") or []
    counts = {
        "severe_mobile_failure": sum((r.get("cue_answers") or {}).get("severe_mobile_failure") == "yes" for r in reps),
        "large_blank_section_gap": sum((r.get("cue_answers") or {}).get("large_blank_section_gap") == "yes" for r in reps),
        "recurring_readability_problem": sum((r.get("cue_answers") or {}).get("recurring_readability_problem") == "yes" for r in reps),
        "image_text_obstruction": sum((r.get("calibration_cues") or {}).get("image_text_obstruction", {}).get("choice") == "yes" for r in reps),
    }
    before = int(result["score"])
    low, high = [], []
    if counts["large_blank_section_gap"] >= 2:
        low.append("repeated major blank intervals or placeholder modules")
    if counts["recurring_readability_problem"] >= 2:
        low.append("repeated material readability or scan-density problems")
    if counts["severe_mobile_failure"] >= 2:
        high.append("repeated severe mobile responsive failure")
    if counts["large_blank_section_gap"] >= 2 and counts["recurring_readability_problem"] >= 2:
        high.append("repeated major blank intervals combined with recurring readability problems")
    if counts["image_text_obstruction"] >= 2:
        high.append("text or UI substantially obscures important imagery in multiple views")
    if high and result["score"] < 75:
        result["score"], result["verdict"] = 75, "high"
    elif low and result["score"] < 50:
        result["score"], result["verdict"] = 50, "medium"
    result["calibration"] = {
        "version": "visual-only-v9-experiment",
        "score_before_floors": before,
        "cue_yes_replicates": counts,
        "applied_low_medium_floors": low,
        "applied_high_floors": high,
        "page_flow_context": page_flow_context(manifest),
    }
    return result


def evaluate_candidate(candidate_dir: Path, api_key: str, replicate_count: int, view_mode: str) -> dict:
    candidate = json.loads((candidate_dir / "candidate.json").read_text(encoding="utf-8"))
    manifest_path = candidate_dir / "input-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {"images": []}
    views = SIX_VIEWS if view_mode == "six" else BASE_VIEWS
    for name in views:
        if not (candidate_dir / f"{name}.jpg").is_file():
            raise FileNotFoundError(f"Required screenshot missing for private candidate input: {name}.jpg")
    input_hashes = {
        f"{name}.jpg": hashlib.sha256((candidate_dir / f"{name}.jpg").read_bytes()).hexdigest()
        for name in views
    }
    nim_visual_review.CUE_QUESTIONS = v9.CUE_QUESTIONS
    nim_visual_review.cue_factor_severities = v9.cue_factor_severities
    nim_visual_review.make_cue_prompt = v9.make_cue_prompt
    nim_visual_review.SCREEN_NAMES = views
    record = {
        "business_name": str(candidate.get("business_name") or "Local business website"),
        "final_url": str(candidate.get("website") or ""),
    }
    audit = {key: {"state": "not_applicable", "severity": None, "source": "excluded",
                   "evidence": "Visual-only calibration; technical audits are excluded."}
             for key in ("broken_images", "interactions")}
    result = nim_visual_review.evaluate(record, candidate_dir, api_key, replicate_count=replicate_count,
                                        audit_factor_assessments=audit,
                                        page_flow_context=page_flow_context(manifest))
    result = apply_v9_floors(result, manifest)
    result["calibration_cues"] = {"method": "visual-only-v9-experiment", "replicates": replicate_count}
    result["views_used"] = list(views)
    result["human_labels_sent_to_model"] = False
    result["input_sha256"] = input_hashes
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--replicates", type=int, default=3)
    parser.add_argument("--view-mode", choices=("four", "six"), required=True)
    args = parser.parse_args()
    api_key = os.environ.get("NVIDIA_NIM_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("NVIDIA_NIM_API_KEY is not configured.")
    candidates = sorted(path for path in args.input_dir.iterdir() if path.is_dir() and (path / "candidate.json").is_file())
    if not candidates:
        raise SystemExit("No private candidate input folders were found.")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    passed = 0
    for index, candidate_dir in enumerate(candidates, 1):
        result = evaluate_candidate(candidate_dir, api_key, args.replicates, args.view_mode)
        (args.output_dir / f"{candidate_dir.name}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        passed += 1
        print(f"Completed candidate {index}/{len(candidates)}: {result['score']} {result['verdict']}", flush=True)
    summary = {"method": "visual-only-v9-experiment", "human_labels_sent_to_model": False,
               "replicates_per_candidate": args.replicates, "candidate_count": passed}
    (args.output_dir / "run_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Completed {passed} candidates.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
