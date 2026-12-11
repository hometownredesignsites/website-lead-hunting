#!/usr/bin/env python3
"""Run blinded v9.22 NIM assessment and fill missing ChatGPT replicate slots."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from aggregate_visual_review_replicates import aggregate as aggregate_replicates
import nim_visual_cue_calibration_v9 as v9_cues
import nim_visual_review
from run_nim_calibration_experiment import apply_v9_floors
from prepare_chatgpt_visual_review import load_candidate
from visual_factor_scoring import ASSESSMENT_VERSION, broken_image_severity, classify_broken_image_audit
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


def broken_image_audit_factor(candidate: dict) -> dict:
    images = (candidate.get("site_checks") or {}).get("broken_images") or {}
    classification = classify_broken_image_audit(images)
    count = classification["confirmed_failed_image_count"]
    if count:
        return {
            "state": "assessed",
            "severity": broken_image_severity(images, count),
            "source": "script_audit",
            "evidence": (f"Source-backed audit confirmed {count} visible customer-facing image(s) failed to load; "
                         "broken content images materially damage page presentation and trust."),
        }
    if classification.get("status") in {"clear", "sampled"}:
        return {
            "state": "assessed", "severity": "none", "source": "script_audit",
            "evidence": "The completed source-backed image audit found no confirmed broken content images.",
        }
    return {
        "state": "uncertain", "severity": None, "source": "script_audit",
        "evidence": f"The image audit status is {classification.get('status')}; no clean or failed result is established.",
    }


def valid_chatgpt_slots(review_dir: Path, result: dict) -> dict[int, dict]:
    """Return validated ChatGPT scorecards keyed by their original replicate slot."""
    slots: dict[int, dict] = {}
    attempts_dir = review_dir / "attempts"
    for index in range(1, 4):
        result_path = attempts_dir / str(index) / "review-result.json"
        status_path = attempts_dir / str(index) / "attempt-status.json"
        try:
            attempt = json.loads(result_path.read_text(encoding="utf-8"))
            status = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        review = attempt.get("review") if isinstance(attempt, dict) else None
        if (status.get("status") == "passed" and isinstance(review, dict)
                and attempt.get("status") == "passed"
                and review.get("scorecard_validation_status") == "valid"
                and isinstance(review.get("visual_opportunity_score"), int)
                and review.get("visual_verdict") in {"pass", "medium", "high"}):
            slots[index] = {"replicate": index, **review, "provider": "ChatGPT"}
    # Use a complete saved aggregate to recover slots when older artifacts lack
    # individual attempt files; per-attempt evidence remains authoritative.
    review = result.get("review") if isinstance(result.get("review"), dict) else {}
    if (result.get("status") == "passed" and review.get("scorecard_validation_status") == "valid"
            and result.get("replicate_count_required") == 3
            and result.get("replicates_completed") == 3):
        for index, item in enumerate(review.get("replicate_reviews") or [], 1):
            if index > 3 or index in slots:
                continue
            if isinstance(item, dict) and isinstance(item.get("visual_opportunity_score"), int):
                slots[index] = {**item, "replicate": index, "provider": "ChatGPT"}
    return slots


def should_skip_nim(result: dict, chatgpt_slots: dict[int, dict], enabled: bool) -> bool:
    review = result.get("review") if isinstance(result.get("review"), dict) else {}
    return bool(
        enabled
        and result.get("status") == "passed"
        and result.get("scorecard_validation_status") == "valid"
        and result.get("replicate_count_required") == 3
        and result.get("replicates_completed") == 3
        and review.get("site_outcome", review.get("visual_verdict")) == "high"
        and len(chatgpt_slots) == 3
        and all(item.get("visual_verdict", item.get("site_outcome")) == "high"
                for item in chatgpt_slots.values())
    )


def nim_replicate_review(candidate_id: str, item: dict,
                         minimum_score: int | None = None,
                         minimum_score_reason: str | None = None) -> dict:
    scoring = item["scoring"]
    raw_score = int(scoring["score"])
    raw_verdict = str(scoring["verdict"])
    score = max(raw_score, minimum_score) if minimum_score is not None else raw_score
    verdict = "high" if score >= 75 else "medium" if score >= 50 else "pass"
    floor_applied = score > raw_score
    score_calibration = {"version": ASSESSMENT_VERSION, "factor_points": {
        key: {"points": value} for key, value in (scoring.get("factor_points") or {}).items()
    }, "score_contributions": scoring.get("score_contributions", []),
        "stale_copyright_points": scoring.get("stale_copyright_points", 0),
        "dated_style_corroboration_points": scoring.get("dated_style_corroboration_points", 0),
        "http_only_transport_status": scoring.get("http_only_transport_status", "unknown"),
        "http_only_points": scoring.get("http_only_points", 0),
        "mobile_layout_overflow": scoring.get("mobile_layout_overflow"),
        "score_before_mobile_layout_floor": scoring.get("score_before_mobile_layout_floor"),
        "mobile_layout_high_floor_points": scoring.get("mobile_layout_high_floor_points", 0)}
    if minimum_score is not None:
        score_calibration["nim_fallback_consistency_floor"] = {
            "applied": floor_applied,
            "score": minimum_score,
            "raw_nim_score": raw_score,
            "reason": minimum_score_reason,
            "source": "at least one valid ChatGPT replicate is High while ChatGPT slots are missing",
        }
    return {
        "candidate_id": candidate_id,
        "provider": "NIM",
        "visual_opportunity_score": score,
        "visual_verdict": verdict,
        "site_outcome": verdict,
        "raw_nim_score": raw_score,
        "raw_nim_verdict": raw_verdict,
        "scorecard_validation_status": "valid",
        "factor_assessments": scoring.get("factors") or {},
        "score_calibration": score_calibration,
        "nim_answers": item.get("answers"),
        "nim_usage": item.get("usage"),
    }


def capture_nim_screenshots_fresh(run_dir: Path, candidate_id: str, candidate: dict,
                                  review_dir: Path) -> tuple[Path, dict]:
    """Capture the staged-scroll and text-detail NIM set without changing ChatGPT's four views."""
    def run_capture(command: list[str], label: str) -> None:
        completed = subprocess.run(command, check=False, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if completed.returncode:
            detail = (completed.stderr or completed.stdout).strip()[-2000:]
            raise RuntimeError(f"{label} failed (exit {completed.returncode}): {detail}")

    fresh_dir = review_dir / "nim-fresh-captures"
    fresh_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["WEBSITE_CAPTURE_HEADLESS"] = "true"
    run_capture([
        sys.executable, str(Path(__file__).with_name("recapture_visual_review_screenshots.py")),
        "--run-dir", str(run_dir), "--candidate-id", candidate_id, "--output-dir", str(fresh_dir),
    ], "NIM desktop/mobile recapture")

    nav_probe_dir = review_dir / "nim-mobile-navigation"
    run_capture([
        sys.executable, str(Path(__file__).with_name("capture_mobile_navigation.py")),
        "--url", str(candidate.get("final_url") or candidate.get("canonical_url") or ""),
        "--output-dir", str(nav_probe_dir),
    ], "NIM mobile navigation probe")
    mobile_navigation_audit = json.loads(
        (nav_probe_dir / "mobile-navigation-audit.json").read_text(encoding="utf-8")
    )

    probe_root = review_dir / "nim-scroll-probe"
    probe_candidate_dir = probe_root / candidate_id
    probe_candidate_dir.mkdir(parents=True, exist_ok=True)
    probe_candidate = {"business_name": candidate.get("business_name"),
                       "website": candidate.get("final_url") or candidate.get("canonical_url")}
    (probe_candidate_dir / "candidate.json").write_text(
        json.dumps(probe_candidate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    run_capture([
        sys.executable, str(Path(__file__).with_name("capture_scrolled_header_probe.py")),
        "--input-dir", str(probe_root),
    ], "NIM scrolled-desktop recapture")

    fresh_manifest = json.loads((fresh_dir / "recapture-manifest.json").read_text(encoding="utf-8"))
    captures_by_viewport = {item.get("viewport"): item for item in fresh_manifest.get("screenshots", [])}
    screenshots_dir = review_dir / "nim-screenshots"
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    images = []
    for capture in fresh_manifest.get("screenshots", []):
        viewport = capture.get("viewport")
        if viewport not in {"desktop", "mobile"}:
            continue
        if not (capture.get("scroll_validation") or {}).get("verified"):
            raise RuntimeError(f"NIM {viewport} recapture did not verify a distinct scrolled mid view.")
        for view, field in (("top", "path"), ("mid", "mid_path"), ("lower", "lower_path"),
                            ("bottom", "bottom_path")):
            source = fresh_dir / str(capture.get(field) or "")
            if not source.is_file():
                raise FileNotFoundError(f"NIM {viewport}_{view} screenshot was not captured.")
            target = screenshots_dir / f"{viewport}_{view}.jpg"
            from PIL import Image
            with Image.open(source) as image:
                image.convert("RGB").save(target, format="JPEG", quality=90, optimize=True)
            if view == "top":
                source_top = 0
            elif view == "mid":
                source_top = int((capture.get("scroll_validation") or {}).get("capture_scroll_px") or 0)
            elif view == "lower":
                source_top = int(capture.get("lower_capture_scroll_px") or 0)
            else:
                source_top = int(capture.get("bottom_capture_scroll_px") or 0)
            images.append({
                "viewport": viewport, "view": view, "path": str(target),
                "source_top_px": source_top,
                "scrollable_height_px": int((capture.get("scroll_validation") or {}).get("scrollable_range_px") or 0),
                "source_dimensions": {"width": capture.get("width"),
                                      "height": 900 if viewport == "desktop" else 844},
                "crop": "fresh browser viewport screenshot after verified scrolling",
            })
    nav_capture = nav_probe_dir / "mobile_navigation_open.png"
    if nav_capture.is_file():
        from PIL import Image, ImageDraw, ImageFont
        mobile_top_path = screenshots_dir / "mobile_top.jpg"
        try:
            label_font = ImageFont.truetype("DejaVuSans.ttf", 22)
        except OSError:
            label_font = ImageFont.load_default()
        with Image.open(mobile_top_path) as initial, Image.open(nav_capture) as opened:
            initial_rgb, opened_rgb = initial.convert("RGB"), opened.convert("RGB")
            height = max(initial_rgb.height, opened_rgb.height)
            comparison = Image.new("RGB", (initial_rgb.width + opened_rgb.width, height + 38), "#16202a")
            draw = ImageDraw.Draw(comparison)
            draw.text((10, 8), "MOBILE TOP · CLOSED", fill="white", font=label_font)
            draw.text((initial_rgb.width + 10, 8), "MOBILE MENU · OPENED", fill="white", font=label_font)
            comparison.paste(initial_rgb, (0, 38))
            comparison.paste(opened_rgb, (initial_rgb.width, 38))
            comparison.save(mobile_top_path, format="JPEG", quality=90, optimize=True)
        for item in images:
            if item.get("view") == "top" and item.get("viewport") == "mobile":
                item["source_dimensions"] = {"width": comparison.width, "height": comparison.height}
                item["crop"] = "labeled side-by-side mobile top and safely opened navigation comparison"
    scroll_image = probe_candidate_dir / "desktop_scroll.jpg"
    if not scroll_image.is_file():
        raise FileNotFoundError("NIM desktop_scroll screenshot was not captured.")
    target = screenshots_dir / "desktop_scroll.jpg"
    shutil.copyfile(scroll_image, target)
    probe_manifest = json.loads((probe_candidate_dir / "input-manifest.json").read_text(encoding="utf-8"))
    staged_sequences = {"desktop": [], "mobile": []}
    for item in probe_manifest.get("images", []):
        view = str(item.get("view") or "")
        if view.startswith(("desktop_scroll_", "mobile_scroll_")):
            source = probe_candidate_dir / str(item.get("path") or "")
            if not source.is_file():
                raise FileNotFoundError(f"NIM staged-scroll screenshot is missing: {view}")
            staged_target = screenshots_dir / f"{view}.jpg"
            shutil.copyfile(source, staged_target)
            staged_sequences[str(item.get("viewport"))].append({**item, "path": str(staged_target)})
        elif view == "desktop_scroll":
            images.append({**item, "path": str(target)})

    # Nemotron rejects oversized image batches. Preserve every source frame in
    # the artifact, but present each four-frame trajectory as one labeled sheet.
    from PIL import Image, ImageDraw, ImageFont
    try:
        sequence_label_font = ImageFont.truetype("DejaVuSans.ttf", 28)
    except OSError:
        sequence_label_font = ImageFont.load_default()
    for viewport in ("desktop", "mobile"):
        frames = sorted(staged_sequences[viewport], key=lambda item: item["view"])
        if len(frames) != 4:
            raise RuntimeError(f"NIM {viewport} scroll sequence has {len(frames)} frames; expected four.")
        with Image.open(frames[0]["path"]) as first:
            frame_width, frame_height = first.size
        label_height = 52
        sheet = Image.new("RGB", (frame_width * 2, (frame_height + label_height) * 2), "#16202a")
        draw = ImageDraw.Draw(sheet)
        for index, frame in enumerate(frames):
            col, row = index % 2, index // 2
            x, y = col * frame_width, row * (frame_height + label_height)
            draw.rectangle((x, y, x + frame_width, y + label_height), fill="#16202a")
            draw.text((x + 12, y + 8), frame["view"], fill="white", font=sequence_label_font)
            with Image.open(frame["path"]) as image:
                sheet.paste(image.convert("RGB"), (x, y + label_height))
        sheet_name = f"{viewport}_scroll_sequence"
        sheet_path = screenshots_dir / f"{sheet_name}.jpg"
        sheet.save(sheet_path, format="JPEG", quality=92, optimize=True)
        images.append({"viewport": viewport, "view": sheet_name, "path": str(sheet_path),
                       "source_dimensions": {"width": sheet.width, "height": sheet.height},
                       "crop": "2x2 contact sheet of the four ordered staged wheel-scroll frames"})

    # Enlarge the bottom half of each bottom capture so low-contrast text and
    # color clashes remain legible at NIM's image-token resolution.
    from PIL import Image
    for viewport in ("desktop", "mobile"):
        bottom_capture = captures_by_viewport.get(viewport) or {}
        source = fresh_dir / f"{viewport}_bottom.png"
        if not source.is_file():
            raise FileNotFoundError(f"NIM {viewport} bottom screenshot is missing for text detail.")
        with Image.open(source) as image:
            crop_top = int(image.height * 0.46)
            detail = image.crop((0, crop_top, image.width, image.height))
            detail = detail.resize((detail.width * 2, detail.height * 2), Image.Resampling.LANCZOS)
            name = f"{viewport}_bottom_text_detail"
            detail_path = screenshots_dir / f"{name}.jpg"
            detail.convert("RGB").save(detail_path, format="JPEG", quality=94, optimize=True)
            images.append({"viewport": viewport, "view": name, "path": str(detail_path),
                           "source_top_px": int(bottom_capture.get("bottom_capture_scroll_px") or 0) + crop_top,
                           "source_dimensions": {"width": detail.width, "height": detail.height},
                           "scrollable_height_px": int((bottom_capture.get("scroll_validation") or {}).get("scrollable_range_px") or 0),
                           "crop": "2x enlarged lower half of the verified bottom viewport for text-legibility review"})
    manifest = {"method_version": "visual-only-v9.24", "images": images,
                "recapture_manifest": fresh_manifest,
                "mobile_navigation_audit": mobile_navigation_audit,
                "desktop_scroll_capture": probe_manifest.get("desktop_scroll_capture"),
                "scroll_sequence": probe_manifest.get("scroll_sequence")}
    (screenshots_dir / "input-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return screenshots_dir, manifest


def _normalized_host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").casefold().removeprefix("www.")
    except ValueError:
        return ""


def reuse_prior_nim_screenshots(prior_screenshots_dir: Path, candidate_id: str,
                                candidate: dict, review_dir: Path,
                                fresh_capture_error: Exception,
                                prior_run_id: str | None = None) -> tuple[Path, dict]:
    """Copy a complete, same-site NIM capture set from a prior retry artifact."""
    source_dir = prior_screenshots_dir.resolve()
    if source_dir.parent.name != candidate_id:
        raise ValueError("Prior NIM screenshot artifact belongs to a different candidate.")
    manifest_path = source_dir / "input-manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Prior NIM capture manifest is missing: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected_host = _normalized_host(str(candidate.get("final_url") or candidate.get("canonical_url") or ""))
    if not expected_host:
        raise ValueError("Candidate does not include a usable public URL for prior NIM screenshot validation.")
    recapture = manifest.get("recapture_manifest") or {}
    captures = {item.get("viewport"): item for item in recapture.get("screenshots", [])
                if isinstance(item, dict)}
    for viewport in ("desktop", "mobile"):
        capture = captures.get(viewport) or {}
        if (capture.get("status") != "captured"
                or not (capture.get("scroll_validation") or {}).get("verified")
                or _normalized_host(str(capture.get("final_url") or "")) != expected_host):
            raise ValueError(f"Prior NIM {viewport} capture is incomplete, unverified, or for a different site.")
    if not isinstance(manifest.get("mobile_navigation_audit"), dict):
        raise ValueError("Prior NIM manifest is missing its mobile navigation audit.")
    if not isinstance(manifest.get("desktop_scroll_capture"), dict):
        raise ValueError("Prior NIM manifest is missing its staged desktop scroll audit.")
    sequences = {item.get("viewport"): item for item in manifest.get("scroll_sequence", [])
                 if isinstance(item, dict)}
    for viewport in ("desktop", "mobile"):
        if len((sequences.get(viewport) or {}).get("frames", [])) != 4:
            raise ValueError(f"Prior NIM manifest is missing its four-frame {viewport} scroll sequence.")

    required_files = {
        "desktop_top": "desktop_top.jpg", "desktop_mid": "desktop_mid.jpg",
        "desktop_lower": "desktop_lower.jpg", "desktop_bottom": "desktop_bottom.jpg",
        "mobile_top": "mobile_top.jpg", "mobile_mid": "mobile_mid.jpg",
        "mobile_lower": "mobile_lower.jpg", "mobile_bottom": "mobile_bottom.jpg",
        "desktop_scroll": "desktop_scroll.jpg",
        "desktop_scroll_sequence": "desktop_scroll_sequence.jpg",
        "mobile_scroll_sequence": "mobile_scroll_sequence.jpg",
        "desktop_bottom_text_detail": "desktop_bottom_text_detail.jpg",
        "mobile_bottom_text_detail": "mobile_bottom_text_detail.jpg",
    }
    entries = {str(item.get("view")): item for item in manifest.get("images", [])
               if isinstance(item, dict)}
    missing = sorted(set(required_files) - set(entries))
    if missing:
        raise ValueError(f"Prior NIM screenshot manifest is incomplete; missing views: {', '.join(missing)}")

    screenshots_dir = review_dir / "nim-screenshots"
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    remapped_manifest = dict(manifest)
    remapped_images = []
    from PIL import Image
    for view, filename in required_files.items():
        source = (source_dir / filename).resolve()
        if not source.is_relative_to(source_dir) or not source.is_file():
            raise FileNotFoundError(f"Prior NIM screenshot is missing or outside its artifact directory: {filename}")
        with Image.open(source) as image:
            image.verify()
        target = screenshots_dir / filename
        shutil.copy2(source, target)
        remapped_images.append({**entries[view], "path": str(target)})
    remapped_manifest["images"] = remapped_images
    remapped_manifest["capture_reuse"] = {
        "used_prior_screenshots": True,
        "reason": f"Fresh NIM capture failed: {type(fresh_capture_error).__name__}: {fresh_capture_error}",
        "source_review_run_id": prior_run_id,
        "source_artifact_directory": str(prior_screenshots_dir),
        "candidate_id": candidate_id,
        "validated_site_host": expected_host,
    }
    (screenshots_dir / "input-manifest.json").write_text(
        json.dumps(remapped_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return screenshots_dir, remapped_manifest


def capture_nim_screenshots(run_dir: Path, candidate_id: str, candidate: dict,
                            review_dir: Path, prior_screenshots_dir: Path | None = None,
                            prior_run_id: str | None = None) -> tuple[Path, dict]:
    """Prefer fresh captures and fall back to a validated prior artifact on capture errors."""
    try:
        return capture_nim_screenshots_fresh(run_dir, candidate_id, candidate, review_dir)
    except (RuntimeError, OSError, ValueError, json.JSONDecodeError,
            subprocess.SubprocessError) as fresh_error:
        if prior_screenshots_dir is None:
            raise
        try:
            return reuse_prior_nim_screenshots(
                prior_screenshots_dir, candidate_id, candidate, review_dir,
                fresh_error, prior_run_id,
            )
        except (OSError, ValueError, json.JSONDecodeError) as fallback_error:
            raise RuntimeError(
                f"Fresh NIM capture failed ({type(fresh_error).__name__}: {fresh_error}); "
                f"prior screenshots were unavailable or invalid ({type(fallback_error).__name__}: {fallback_error})."
            ) from fresh_error


def build_effective_replicates(review_dir: Path, candidate_id: str, result: dict,
                               nim: dict) -> tuple[dict, list[dict]]:
    """Keep ChatGPT successes in their slots and fill only failed slots with NIM."""
    chatgpt_slots = valid_chatgpt_slots(review_dir, result)
    nim_items = list(nim.get("replicates") or [])
    fallback_map = []
    selected = {}
    next_nim = iter(nim_items)
    chatgpt_high_present = any(
        item.get("visual_verdict", item.get("site_outcome")) == "high"
        for item in chatgpt_slots.values()
    )
    fallback_minimum_score = 50 if chatgpt_high_present else None
    fallback_minimum_reason = (
        "Avoid a High/Pass conflict when NIM replaces a missing ChatGPT replicate."
        if chatgpt_high_present else None
    )
    for slot in range(1, 4):
        if slot in chatgpt_slots:
            selected[slot] = chatgpt_slots[slot]
            continue
        item = next(next_nim, None)
        if item is None:
            continue
        selected[slot] = {
            **nim_replicate_review(candidate_id, item, fallback_minimum_score,
                                   fallback_minimum_reason),
            "replicate": slot,
        }
        fallback_map.append({
            "slot": slot, "provider": "NIM", "nim_replicate": item.get("replicate"),
            "minimum_score": fallback_minimum_score,
            "minimum_score_reason": fallback_minimum_reason,
        })

    attempt_root = review_dir / "effective-replicates"
    for slot in range(1, 4):
        folder = attempt_root / str(slot)
        folder.mkdir(parents=True, exist_ok=True)
        review = selected.get(slot)
        if review is None:
            (folder / "review-result.json").write_text(json.dumps({
                "status": "retry-needed", "scorecard_validation_status": "incomplete",
                "review": None,
            }, indent=2) + "\n", encoding="utf-8")
            (folder / "attempt-status.json").write_text(json.dumps({
                "status": "retry-needed", "retryable": True,
                "failure_class": "no_valid_chatgpt_or_nim_replicate",
            }, indent=2) + "\n", encoding="utf-8")
            continue
        effective_review = dict(review)
        effective_review["effective_replicate"] = slot
        effective_review["provider"] = review.get("provider", "ChatGPT")
        if "scorecard_validation_status" not in effective_review:
            effective_review["scorecard_validation_status"] = "valid"
        attempt_result = {"status": "passed", "site_outcome": effective_review.get("visual_verdict"),
                          "scorecard_validation_status": "valid", "review": effective_review}
        (folder / "review-result.json").write_text(json.dumps(attempt_result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (folder / "attempt-status.json").write_text(json.dumps({"status": "passed", "retryable": False}, indent=2) + "\n", encoding="utf-8")

    mixed_path = review_dir / "effective-review-result.json"
    aggregate_replicates(attempt_root, mixed_path)
    mixed = json.loads(mixed_path.read_text(encoding="utf-8"))
    mixed_review = mixed.get("review") or {}
    mixed_review["replicate_providers"] = [
        {"replicate": slot, "provider": selected[slot].get("provider", "ChatGPT")}
        for slot in sorted(selected)
    ]
    mixed_review["nim_fallback_slots"] = fallback_map
    mixed["review"] = mixed_review
    return mixed, fallback_map


def apply_nim_fallback_calibration(mixed: dict, nim: dict, fallback_map: list[dict]) -> dict:
    """Preserve v9.22 consensus floors when NIM fills one or more ChatGPT slots."""
    if not fallback_map or mixed.get("status") != "passed":
        return mixed
    review = mixed.get("review") or {}
    score = review.get("visual_opportunity_score")
    calibration = nim.get("calibration") or {}
    raw_nim_score = calibration.get("score_before_floors")
    high_reasons = calibration.get("applied_high_floors") or []
    low_reasons = calibration.get("applied_low_medium_floors") or []
    floor = None
    reasons = []
    if high_reasons and isinstance(raw_nim_score, int) and raw_nim_score < 75:
        floor, reasons = 75, high_reasons
    elif low_reasons and isinstance(raw_nim_score, int) and raw_nim_score < 50:
        floor, reasons = 50, low_reasons
    applied = bool(floor is not None and isinstance(score, int) and score < floor)
    if applied:
        score = floor
        verdict = "high" if floor == 75 else "medium"
        review.update({"visual_opportunity_score": score, "visual_verdict": verdict, "site_outcome": verdict})
        score_calibration = review.get("score_calibration") or {}
        score_calibration["nim_fallback_calibration_floor"] = {
            "applied": True, "score": floor, "reasons": reasons,
            "source": "three-replicate v9.22 NIM consensus",
        }
        score_calibration["final_score_applied"] = score
        review["score_calibration"] = score_calibration
    review["nim_fallback_calibration_floor"] = {
        "applied": applied, "score": floor if applied else None,
        "reasons": reasons,
        "source": "three-replicate v9.22 NIM consensus",
    }
    mixed["review"] = review
    mixed["site_outcome"] = review.get("site_outcome", mixed.get("site_outcome"))
    return mixed


def summarize_page_flow(images: list[dict]) -> dict:
    """Match the local v6 page-flow context passed to the cue prompt."""
    mid_views = {item.get("viewport"): item for item in images if item.get("view") == "mid"}
    summary = {}
    for viewport in ("desktop", "mobile"):
        item = mid_views.get(viewport) or {}
        dimensions = item.get("source_dimensions") or {}
        if isinstance(dimensions, dict):
            page_height = dimensions.get("height", 0)
        else:
            page_height = dimensions[1] if len(dimensions) > 1 else 0
        top = item.get("source_top_px", 0)
        if (str(item.get("crop") or "").startswith("fresh browser viewport")
                and item.get("scrollable_height_px") is not None and page_height):
            page_height = int(item["scrollable_height_px"]) + int(page_height)
        summary[viewport] = {
            "mid_capture_starts_at_px": top,
            "full_page_height_px": page_height,
            "percent_down_page": round(100 * top / page_height) if page_height else None,
        }
    return summary


def run(run_dir: Path, candidate_id: str, review_dir: Path, skip_on_high: bool,
        prior_screenshots_dir: Path | None = None, prior_run_id: str | None = None) -> dict:
    result_path = review_dir / "website-review" / "review-result.json"
    envelope_path = review_dir / "review-envelope.json"
    result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.is_file() else {
        "status": "failed", "site_outcome": "uncertain",
        "review_execution_status": "incomplete", "scorecard_validation_status": "incomplete",
        "replicate_count_required": 3, "replicates_completed": 0,
        "errors": ["ChatGPT did not produce a complete three-replicate scorecard."],
    }
    review = result.get("review") if isinstance(result.get("review"), dict) else {}
    chatgpt_slots = valid_chatgpt_slots(review_dir, result)
    if should_skip_nim(result, chatgpt_slots, skip_on_high):
        prior_nim = review.get("nim_assessment")
        nim_assessment = {
            "status": "skipped",
            "reason": "SkipNimOnHigh is enabled and all three ChatGPT replicates rated the site High.",
        }
        if isinstance(prior_nim, dict) and prior_nim.get("status") == "failed":
            nim_assessment["prior_failed_attempt"] = {
                **prior_nim,
                "source_review_run_id": prior_run_id,
            }
        review["nim_assessment"] = nim_assessment
        result["review"] = review
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        outcome = {
            "status": "passed", "nim_status": "skipped", "reason": "chatgpt_high",
            "final_score": review.get("visual_opportunity_score"),
            "final_verdict": review.get("site_outcome", review.get("visual_verdict")),
            "final_scoring_provider": "ChatGPT",
        }
    else:
        key = os.environ.get("NVIDIA_NIM_API_KEY", "").strip()
        if not key:
            raise RuntimeError("NVIDIA_NIM_API_KEY is not configured as a GitHub Actions secret.")
        candidate = load_candidate(run_dir, candidate_id)
        nim_dir, nim_manifest = capture_nim_screenshots(
            run_dir, candidate_id, candidate, review_dir,
            prior_screenshots_dir=prior_screenshots_dir,
            prior_run_id=prior_run_id,
        )
        # Keep page-flow measurements aligned with whichever screenshot set is
        # used, including a validated prior capture after a recapture failure.
        nim_candidate = dict(candidate)
        fresh_capture_manifest = nim_manifest.get("recapture_manifest") or {}
        fresh_page_flow = {
            str(item.get("viewport")): item.get("page_flow")
            for item in (fresh_capture_manifest.get("screenshots") or [])
            if item.get("viewport") in {"desktop", "mobile"}
            and isinstance(item.get("page_flow"), dict)
        }
        if fresh_page_flow:
            nim_candidate["visual_page_flow"] = {
                **(candidate.get("visual_page_flow") or {}), **fresh_page_flow
            }
        chatgpt_replicates = chatgpt_attempt_reviews(review_dir, result)
        # Interactions are excluded from visual-design labels. Broken customer
        # images remain a scored visual defect and require source-backed audit evidence.
        audit_factors = {
            "broken_images": broken_image_audit_factor(candidate),
        }
        page_flow_context = str(summarize_page_flow(nim_manifest.get("images", [])))
        # Use the same v9 question inventory, deterministic cue scoring, and
        # calibrated floors validated by the blinded v9 cohort replay; expanded
        # capture coverage and more specific navigation cues are development changes.
        nim_visual_review.CUE_QUESTIONS = v9_cues.CUE_QUESTIONS
        nim_visual_review.cue_factor_severities = v9_cues.cue_factor_severities
        nim_visual_review.make_cue_prompt = v9_cues.make_cue_prompt
        nim_visual_review.SCREEN_NAMES = (
            "desktop_top", "desktop_mid", "desktop_lower", "desktop_bottom",
            "mobile_top", "mobile_mid", "mobile_lower", "mobile_bottom",
            "desktop_scroll_sequence", "mobile_scroll_sequence",
            "desktop_bottom_text_detail", "mobile_bottom_text_detail",
        )
        mobile_navigation_audit = nim_manifest.get("mobile_navigation_audit") or {}
        if mobile_navigation_audit.get("status") == "confirmed_unusable":
            audit_factors["interactions"] = {
                "state": "assessed", "severity": "severe", "source": "script_audit",
                "evidence": str(mobile_navigation_audit.get("evidence") or
                                "A safe mobile menu-toggle probe did not expose usable navigation links."),
            }
        elif mobile_navigation_audit.get("status") == "menu_opened_with_visible_links":
            audit_factors["interactions"] = {
                "state": "assessed", "severity": "none", "source": "script_audit",
                "evidence": str(mobile_navigation_audit.get("evidence") or
                                "The mobile menu toggle opened and exposed visible navigation links."),
            }
        else:
            audit_factors["interactions"] = {
                "state": "not_applicable", "severity": None, "source": "script_audit",
                "evidence": ("The bounded mobile navigation probe did not establish a menu interaction result: "
                             + str(mobile_navigation_audit.get("status") or "not assessed") + "."),
            }
        nim = nim_visual_review.evaluate(nim_candidate, nim_dir, key, replicate_count=3,
                                         audit_factor_assessments=audit_factors,
                                         page_flow_context=page_flow_context,
                                         diagnostics_dir=review_dir / "nim-replicate-diagnostics")
        copyright_footer_signal = (
            (review.get("script_audit_evidence") or {}).get("copyright_footer_signal") or {}
        )
        nim = apply_v9_floors(
            nim, nim_manifest,
            str(candidate.get("hero_media", {}).get("status") or "unknown"),
            copyright_footer_signal,
            mobile_navigation_audit,
        )
        nim["candidate_id"] = candidate_id
        if nim_manifest.get("capture_reuse"):
            nim["capture_reuse"] = nim_manifest["capture_reuse"]
        nim["views_used"] = [
            "desktop_top", "desktop_mid", "desktop_lower", "desktop_bottom",
            "mobile_top", "mobile_mid", "mobile_lower", "mobile_bottom",
            "desktop_scroll_sequence", "mobile_scroll_sequence",
            "desktop_bottom_text_detail", "mobile_bottom_text_detail",
        ]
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
                    }, "score_contributions": scoring.get("score_contributions", []),
                        "stale_copyright_points": scoring.get("stale_copyright_points", 0),
                        "dated_style_corroboration_points": scoring.get("dated_style_corroboration_points", 0),
                        "http_only_transport_status": scoring.get("http_only_transport_status", "unknown"),
                        "http_only_points": scoring.get("http_only_points", 0)},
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

        chatgpt_aggregate = {
            "status": result.get("status"),
            "review_execution_status": result.get("review_execution_status"),
            "scorecard_validation_status": result.get("scorecard_validation_status"),
            "visual_opportunity_score": review.get("visual_opportunity_score"),
            "site_outcome": review.get("site_outcome"),
            "replicate_scores": review.get("replicate_scores"),
            "replicate_reviews": review.get("replicate_reviews"),
            "errors": result.get("errors", []),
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
        mixed_result, fallback_map = build_effective_replicates(
            review_dir, candidate_id, result, nim
        )
        mixed_result = apply_nim_fallback_calibration(mixed_result, nim, fallback_map)
        mixed_review = mixed_result.get("review") or {}
        mixed_review.update({
            "candidate_id": candidate_id,
            "final_scoring_provider": "ChatGPT+NIM" if fallback_map else "ChatGPT",
            "chatgpt_aggregate": chatgpt_aggregate,
            "nim_assessment": nim,
        })
        result.update({
            "status": mixed_result.get("status", "failed"),
            "review_execution_status": mixed_result.get("review_execution_status", "incomplete"),
            "replicate_count_required": 3,
            "replicates_completed": mixed_result.get("replicates_completed", 0),
            "replicate_statuses": mixed_result.get("replicate_statuses", []),
            "site_outcome": mixed_result.get("site_outcome", "uncertain"),
            "scorecard_validation_status": mixed_result.get("scorecard_validation_status", "incomplete"),
            "review": mixed_review,
            "errors": mixed_result.get("errors", []),
        })
        if result["status"] != "passed":
            result["replicates_completed"] = len(mixed_review.get("replicate_reviews") or [])
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        nim_calibration = nim.get("calibration") or {}
        outcome = {
            "status": result["status"],
            "nim_status": "completed",
            "nim_score": nim.get("score"),
            "nim_verdict": nim.get("verdict"),
            "nim_score_before_floors": nim_calibration.get("score_before_floors"),
            "nim_replicate_scores": [
                item.get("scoring", {}).get("score") for item in nim.get("replicates", [])
            ],
            "final_score": mixed_review.get("visual_opportunity_score"),
            "final_verdict": result["site_outcome"],
            "final_scoring_provider": mixed_review.get("final_scoring_provider"),
            "nim_fallback_slots": fallback_map,
            "capture_reuse": nim.get("capture_reuse"),
        }

    envelope = json.loads(envelope_path.read_text(encoding="utf-8")) if envelope_path.is_file() else {}
    chatgpt_status = envelope.get("chatgpt_status") or envelope.get("status") or "not_run"
    chatgpt_failure_class = envelope.get("chatgpt_failure_class") or envelope.get("failure_class")
    chatgpt_error = envelope.get("chatgpt_error") or envelope.get("error")
    envelope.update({
        # `status` remains the compatibility alias for the final overall result.
        "status": outcome["status"],
        "overall_status": outcome["status"],
        "chatgpt_status": chatgpt_status,
        "chatgpt_failure_class": chatgpt_failure_class if chatgpt_status != "passed" else None,
        "chatgpt_error": chatgpt_error if chatgpt_status != "passed" else None,
        "nim_status": outcome["nim_status"],
        "nim_reason": outcome.get("reason"), "nim_error": None,
        "nim_score": outcome.get("nim_score"),
        "nim_verdict": outcome.get("nim_verdict"),
        "nim_replicate_scores": outcome.get("nim_replicate_scores"),
        "final_scoring_provider": outcome.get("final_scoring_provider"),
        "final_score": outcome.get("final_score"),
        "final_verdict": outcome.get("final_verdict"),
    })
    outcome["overall_status"] = outcome["status"]
    outcome["chatgpt_status"] = chatgpt_status
    envelope_path.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(outcome))
    return outcome


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--review-dir", type=Path, required=True)
    parser.add_argument("--skip-nim-on-high", choices=("true", "false"), required=True)
    parser.add_argument("--prior-screenshots-dir", type=Path)
    parser.add_argument("--prior-run-id")
    args = parser.parse_args()
    try:
        outcome = run(args.run_dir, args.candidate_id, args.review_dir,
                      args.skip_nim_on_high == "true", args.prior_screenshots_dir,
                      args.prior_run_id)
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write(f"status={outcome['status']}\n")
                output.write(f"overall_status={outcome['overall_status']}\n")
                output.write(f"chatgpt_status={outcome['chatgpt_status']}\n")
                output.write(f"nim_status={outcome['nim_status']}\n")
        return 0
    except Exception as exc:
        review_path = args.review_dir / "website-review" / "review-result.json"
        if review_path.is_file():
            result = json.loads(review_path.read_text(encoding="utf-8"))
            review = result.get("review") or {}
            review["nim_assessment"] = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
            if result.get("status") != "passed" or result.get("scorecard_validation_status") != "valid":
                result.update({"status": "failed", "site_outcome": "uncertain",
                               "scorecard_validation_status": "incomplete", "review": review,
                               "errors": [f"NIM assessment failed: {type(exc).__name__}: {exc}"]})
            else:
                review["nim_assessment"]["note"] = "The complete ChatGPT result is retained; NIM did not complete its required second assessment."
                result["review"] = review
            review_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        envelope_path = args.review_dir / "review-envelope.json"
        envelope = json.loads(envelope_path.read_text(encoding="utf-8")) if envelope_path.is_file() else {}
        chatgpt_status = envelope.get("chatgpt_status") or envelope.get("status") or "not_run"
        chatgpt_failure_class = envelope.get("chatgpt_failure_class") or envelope.get("failure_class")
        chatgpt_error = envelope.get("chatgpt_error") or envelope.get("error")
        envelope.update({"status": "retry-needed", "overall_status": "retry-needed",
                         "chatgpt_status": chatgpt_status,
                         "chatgpt_failure_class": chatgpt_failure_class if chatgpt_status != "passed" else None,
                         "chatgpt_error": chatgpt_error if chatgpt_status != "passed" else None,
                         "nim_status": "failed", "nim_error": f"{type(exc).__name__}: {exc}"})
        envelope_path.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write("status=retry-needed\n")
                output.write("nim_status=failed\n")
        print(json.dumps({"status": "retry-needed", "nim_status": "failed", "error": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
