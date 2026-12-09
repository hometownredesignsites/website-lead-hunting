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
SEVEN_VIEWS = SIX_VIEWS + ("desktop_scroll",)
RESULT_PROTOCOL = "visual-only-v9.24"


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


def apply_v9_floors(result: dict, manifest: dict, hero_media_status: str,
                    copyright_footer_signal: dict | None = None,
                    mobile_navigation_audit: dict | None = None) -> dict:
    reps = result.get("replicates") or []
    page_flow = {}
    mid_views = {item.get("viewport"): item for item in manifest.get("images", []) if item.get("view") == "mid"}
    for viewport in ("desktop", "mobile"):
        item = mid_views.get(viewport) or {}
        dimensions = item.get("source_dimensions") or {}
        height = dimensions.get("height", 0) if isinstance(dimensions, dict) else 0
        top = int(item.get("source_top_px") or 0)
        scrollable = item.get("scrollable_height_px")
        if str(item.get("crop") or "").startswith("fresh browser viewport") and scrollable and height:
            height = int(scrollable) + int(height)
        if height:
            page_flow[viewport] = {"source_top_px": top, "page_height_px": height,
                                  "percent_down_page": round(100 * top / height)}
    late_mid_views = sum(view.get("percent_down_page", 0) >= 20 for view in page_flow.values())
    counts = {
        "severe_mobile_failure": sum((r.get("cue_answers") or {}).get("severe_mobile_failure") == "yes" for r in reps),
        "mobile_horizontal_clipping": sum((r.get("cue_answers") or {}).get("mobile_horizontal_clipping") == "yes" for r in reps),
        "large_blank_section_gap": sum((r.get("cue_answers") or {}).get("large_blank_section_gap") == "yes" for r in reps),
        "large_blank_placeholder_module": sum((r.get("cue_answers") or {}).get("large_blank_placeholder_module") == "yes" for r in reps),
        "dominant_blank_hero_placeholder": sum((r.get("cue_answers") or {}).get("dominant_blank_hero_placeholder") == "yes" for r in reps),
        "blank_logo_content_placeholders": sum((r.get("cue_answers") or {}).get("blank_logo_content_placeholders") == "yes" for r in reps),
        "recurring_readability_problem": sum((r.get("cue_answers") or {}).get("recurring_readability_problem") == "yes" for r in reps),
        "low_contrast_text": sum((r.get("cue_answers") or {}).get("low_contrast_text") == "yes" for r in reps),
        "navigation_usability_failure": sum((r.get("cue_answers") or {}).get("navigation_usability_failure") == "yes" for r in reps),
        "scroll_navigation_glitch": sum((r.get("cue_answers") or {}).get("scroll_navigation_glitch") == "yes" for r in reps),
        "mobile_navigation_clipped": sum((r.get("cue_answers") or {}).get("mobile_navigation_clipped") == "yes" for r in reps),
        "image_text_obstruction": sum((r.get("cue_answers") or {}).get("image_text_obstruction") == "yes" for r in reps),
        "mobile_menu_layout_failure": sum((r.get("cue_answers") or {}).get("mobile_menu_layout_failure") == "yes" for r in reps),
        "dated_type_spacing": sum(
            (r.get("cue_answers") or {}).get("dated_type_spacing_desktop") == "yes"
            or (r.get("cue_answers") or {}).get("dated_type_spacing_mobile") == "yes" for r in reps),
        "multiple_areas_dated": sum(
            (r.get("cue_answers") or {}).get("multiple_areas_dated_desktop") == "yes"
            or (r.get("cue_answers") or {}).get("multiple_areas_dated_mobile") == "yes" for r in reps),
    }
    freshness_choices = [
        str(((r.get("answers") or {}).get("design_freshness") or {}).get("choice") or "").casefold()
        for r in reps
    ]
    severe_freshness_replicates = sum(choice == "severe" for choice in freshness_choices)
    material_freshness_replicates = sum(choice in {"moderate", "severe"} for choice in freshness_choices)
    footer_signal = copyright_footer_signal if isinstance(copyright_footer_signal, dict) else {}
    older_footer_years = sorted({
        int(year) for year in (footer_signal.get("older_years") or [])
        if isinstance(year, int) or (isinstance(year, str) and year.isdigit())
    })
    late_gallery_replicates = sum(
        1 for r in reps
        if (r.get("calibration_cues") or {}).get("project_timing", {}).get("top_examples") in {"none", "one"}
        and (r.get("calibration_cues") or {}).get("project_timing", {}).get("mid_new_gallery") == "yes"
        and (r.get("calibration_cues") or {}).get("project_timing", {}).get("substantial_content_precedes") == "yes"
        and late_mid_views >= 1
    )
    mobile_page_viewports = page_flow.get("mobile", {}).get("page_height_px", 0) / 844
    long_dated_promo_replicates = sum(
        (r.get("cue_answers") or {}).get("promo_overlay_mobile") == "yes"
        and ((r.get("cue_answers") or {}).get("dated_graphics_mobile") == "yes"
             or (r.get("cue_answers") or {}).get("dated_type_spacing_mobile") == "yes"
             or (r.get("cue_answers") or {}).get("multiple_areas_dated_mobile") == "yes")
        for r in reps
    )
    before = int(result["score"])
    low, high = [], []
    supplemental = result.get("supplemental_calibration_cues") or {}
    supplemental_choice = lambda key: str((supplemental.get(key) or {}).get("choice") or "").casefold()
    overflow_cue = supplemental.get("mobile_overflow") or {}
    overflow_evidence = str(overflow_cue.get("evidence") or "")
    overflow_views = [view for view in ("mobile_top", "mobile_mid", "mobile_lower", "mobile_bottom")
                      if view in overflow_evidence]
    supplemental_mobile_clipping = (
        supplemental_choice("mobile_overflow") == "yes" and len(overflow_views) >= 2
    )
    if counts["large_blank_section_gap"] >= 2:
        low.append("repeated empty project/gallery section following its heading")
    if counts["large_blank_placeholder_module"] >= 2:
        low.append("repeated large blank media/content placeholder modules")
    if counts["recurring_readability_problem"] >= 2:
        low.append("repeated material readability or scan-density problems")
    if counts["mobile_horizontal_clipping"] >= 2 or supplemental_mobile_clipping:
        low.append("repeated key content clipped at mobile viewport edges")
    if counts["low_contrast_text"] >= 2:
        low.append("repeated low-contrast text that makes reading harder")
    if hero_media_status == "present" and late_gallery_replicates >= 2:
        low.append("first distinct supporting project gallery appears after substantial content and scroll")
    if counts["severe_mobile_failure"] >= 2:
        high.append("repeated severe mobile responsive failure")
    if counts["navigation_usability_failure"] >= 2 or counts["scroll_navigation_glitch"] >= 2:
        high.append("repeated visibly broken navigation blocks access to or reading of page sections")
    if counts["mobile_navigation_clipped"] >= 2:
        high.append("multiple NIM replicates confirm primary mobile navigation links are clipped or unreachable")
    mobile_navigation = mobile_navigation_audit if isinstance(mobile_navigation_audit, dict) else {}
    mobile_navigation_status = str(mobile_navigation.get("status") or "not_assessed")
    if mobile_navigation_status == "confirmed_unusable":
        high.append("mobile navigation toggle failed a safe tap probe and exposed no usable navigation links")
    if counts["mobile_menu_layout_failure"] >= 2:
        high.append("multiple NIM replicates confirm the opened mobile navigation is visually unusable")
    if (counts["mobile_horizontal_clipping"] >= 2
            and counts["dated_type_spacing"] >= 2
            and counts["multiple_areas_dated"] >= 2):
        high.append("repeated mobile content clipping combined with dated styling across multiple page areas")
    if counts["dominant_blank_hero_placeholder"] >= 2:
        high.append("dominant empty striped/skeleton media placeholder across repeated views")
    if counts["large_blank_section_gap"] >= 2 and counts["recurring_readability_problem"] >= 2:
        high.append("repeated major blank intervals combined with recurring readability problems")
    if counts["image_text_obstruction"] >= 2:
        high.append("text or UI substantially obscures important imagery in multiple views")
    corroborated_severe_dated_design = (
        severe_freshness_replicates >= 1
        and material_freshness_replicates >= 2
        and bool(older_footer_years)
    )
    if corroborated_severe_dated_design:
        years = ", ".join(str(year) for year in older_footer_years)
        high.append(
            "a severe dated-design finding is corroborated by another NIM replicate "
            f"and independently detected stale copyright footer year(s): {years}"
        )
    palette = supplemental_choice("visual_palette_overload")
    sticky_overlap = supplemental_choice("sticky_navigation_overlap")
    sticky_evidence = str((supplemental.get("sticky_navigation_overlap") or {}).get("evidence") or "")
    sticky_sequence_frames = [f"{viewport}_scroll_{index}"
                              for viewport in ("desktop", "mobile") for index in range(1, 5)
                              if f"{viewport}_scroll_{index}" in sticky_evidence]
    sticky_overlap_supported = sticky_overlap == "yes" and len(set(sticky_sequence_frames)) >= 2
    scroll_capture = manifest.get("desktop_scroll_capture") or {}
    sticky_overlap_count = int(scroll_capture.get("sticky_content_overlap_count") or 0)
    sticky_overlap_measured = sticky_overlap_count >= 2
    text_legibility = supplemental_choice("text_legibility_severity")
    text_legibility_evidence = str((supplemental.get("text_legibility_severity") or {}).get("evidence") or "")
    text_detail_views = [view for view in ("desktop_bottom_text_detail", "mobile_bottom_text_detail")
                         if view in text_legibility_evidence]
    repeated_detail_legibility = text_legibility in {"moderate", "severe"} and len(text_detail_views) == 2
    visual_gaps = supplemental_choice("visual_gap_severity")
    placeholder = supplemental_choice("placeholder_severity")
    service_card_density = supplemental_choice("service_card_density")
    dated_service_icon_grid = supplemental_choice("dated_service_icon_grid")
    if sticky_overlap_supported:
        high.append("scrolled screenshots show fixed or sticky navigation covering page content")
    if palette == "yes" and (sticky_overlap_supported or sticky_overlap_measured
                              or counts["mobile_horizontal_clipping"] >= 2):
        high.append("harsh neon-on-dark palette combines with navigation overlap or repeated mobile clipping")
    if text_legibility in {"moderate", "severe"} and visual_gaps in {"moderate", "severe"}:
        high.append("material text legibility problems combine with major gaps in the page flow")
    if text_legibility == "severe":
        high.append("text is not practically readable in the supplied views")
    elif repeated_detail_legibility:
        low.append("corroborated dark-text legibility issue in desktop and mobile bottom details")
    if placeholder in {"moderate", "severe"}:
        low.append("large or repeated visually incomplete service-card/content modules")
    if service_card_density == "yes":
        low.append("multiple oversized service cards contain sparse content and feel incomplete")
    if mobile_page_viewports >= 12 and long_dated_promo_replicates >= 2:
        high.append("very long mobile page repeats dated graphics and promotional overlays")
    if high and result["score"] < 75:
        result["score"], result["verdict"] = 75, "high"
    elif low and result["score"] < 50:
        result["score"], result["verdict"] = 50, "medium"
    result["calibration"] = {
        "version": "visual-only-v9.24",
        "score_before_floors": before,
        "cue_yes_replicates": counts,
        "design_freshness_severe_replicates": severe_freshness_replicates,
        "design_freshness_moderate_or_severe_replicates": material_freshness_replicates,
        "copyright_footer_support": {
            "older_years": older_footer_years,
            "supports_design_high_floor": corroborated_severe_dated_design,
            "counts_as_standalone_score": False,
        },
        "mobile_navigation_probe": mobile_navigation,
        "hero_media_status_for_page_flow": hero_media_status,
        "page_flow": page_flow,
        "mobile_page_viewports": round(mobile_page_viewports, 1),
        "long_dated_promo_replicates": long_dated_promo_replicates,
        "late_mid_views": late_mid_views,
        "late_gallery_replicates": late_gallery_replicates,
        "applied_low_medium_floors": low,
        "applied_high_floors": high,
        "supplemental_cue_choices": {
            "mobile_overflow": supplemental_choice("mobile_overflow"),
            "mobile_overflow_evidence": overflow_evidence,
            "mobile_overflow_views_cited": overflow_views,
            "mobile_overflow_floor_qualified": supplemental_mobile_clipping,
            "visual_palette_overload": palette,
            "sticky_navigation_overlap": sticky_overlap,
            "sticky_navigation_sequence_frames_cited": sticky_sequence_frames,
            "sticky_navigation_overlap_qualified": sticky_overlap_supported,
            "navigation_usability_failure_replicates": counts["navigation_usability_failure"],
            "scroll_navigation_glitch_replicates": counts["scroll_navigation_glitch"],
            "text_legibility_severity": text_legibility,
            "text_legibility_detail_views_cited": text_detail_views,
            "repeated_detail_legibility_qualified": repeated_detail_legibility,
            "visual_gap_severity": visual_gaps,
            "placeholder_severity": placeholder,
            "service_card_density": service_card_density,
            "dated_service_icon_grid": dated_service_icon_grid,
            "mobile_menu_layout_failure_replicates": counts["mobile_menu_layout_failure"],
        },
        "sticky_navigation_overlap_measured": sticky_overlap_measured,
        "sticky_content_overlap_count": sticky_overlap_count,
        "page_flow_context": page_flow_context(manifest),
    }
    return result


def evaluate_candidate(candidate_dir: Path, api_key: str, replicate_count: int, view_mode: str) -> dict:
    candidate = json.loads((candidate_dir / "candidate.json").read_text(encoding="utf-8"))
    manifest_path = candidate_dir / "input-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {"images": []}
    views = SEVEN_VIEWS if view_mode == "seven" else SIX_VIEWS if view_mode == "six" else BASE_VIEWS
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
    audit = {
        "broken_images": {"state": "uncertain", "severity": None, "source": "script_audit",
                          "evidence": "No automated image audit accompanied this screenshot-only calibration set."},
        "interactions": {"state": "not_applicable", "severity": None, "source": "excluded",
                         "evidence": "Visual-only calibration excludes interaction checks."},
    }
    result = nim_visual_review.evaluate(record, candidate_dir, api_key, replicate_count=replicate_count,
                                        audit_factor_assessments=audit,
                                        page_flow_context=page_flow_context(manifest))
    result = apply_v9_floors(result, manifest, str(candidate.get("hero_media_status") or "unknown"))
    result["calibration_cues"] = {"method": "visual-only-v9-experiment", "replicates": replicate_count}
    result["method_version"] = RESULT_PROTOCOL
    result["views_used"] = list(views)
    result["human_labels_sent_to_model"] = False
    result["input_sha256"] = input_hashes
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--replicates", type=int, default=3)
    parser.add_argument("--view-mode", choices=("four", "six", "seven"), required=True)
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
        views = SEVEN_VIEWS if args.view_mode == "seven" else SIX_VIEWS if args.view_mode == "six" else BASE_VIEWS
        expected_hashes = {
            f"{name}.jpg": hashlib.sha256((candidate_dir / f"{name}.jpg").read_bytes()).hexdigest()
            for name in views
        }
        result_path = args.output_dir / f"{candidate_dir.name}.json"
        if result_path.is_file():
            prior = json.loads(result_path.read_text(encoding="utf-8"))
            if (prior.get("input_sha256") == expected_hashes
                    and prior.get("views_used") == list(views)
                    and prior.get("method_version") == RESULT_PROTOCOL
                    and len(prior.get("replicates") or []) == args.replicates):
                passed += 1
                print(f"Reused unchanged candidate {index}/{len(candidates)}: {prior['score']} {prior['verdict']}", flush=True)
                continue
        result = evaluate_candidate(candidate_dir, api_key, args.replicates, args.view_mode)
        result_path.write_text(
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
