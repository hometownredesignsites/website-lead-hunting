#!/usr/bin/env python3
"""Capture one fixed nine-site cohort and prepare matched four/six-view packets."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

try:
    from .capture_direct_site import capture_one
    from .prepare_chatgpt_visual_review import load_candidate, resolve_screenshot
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from capture_direct_site import capture_one
    from prepare_chatgpt_visual_review import load_candidate, resolve_screenshot


STANDARD_FILES = ("desktop_top.jpg", "desktop_mid.jpg", "mobile_top.jpg", "mobile_mid.jpg")
LOWER_FILES = ("desktop_lower.jpg", "mobile_lower.jpg")
VIEWPORTS = {"desktop": (1440, 900), "mobile": (390, 844)}


def _crop_lower(source: Path, output: Path, viewport: str, mid_top: int) -> dict:
    expected_width, crop_height = VIEWPORTS[viewport]
    with Image.open(source) as image:
        image = image.convert("RGB")
        if image.width != expected_width:
            raise ValueError(f"{viewport} full-page source width {image.width} != {expected_width}px")
        max_scroll = image.height - crop_height
        if max_scroll < 250:
            raise ValueError(f"{viewport} page is too short for a distinct lower-page screenshot")
        top = round(max_scroll * 0.75)
        if abs(top - mid_top) < round(crop_height * 0.65):
            top = max_scroll
        if abs(top - mid_top) < round(crop_height * 0.45):
            raise ValueError(f"{viewport} lower view would duplicate too much of the mid view")
        image.crop((0, top, expected_width, top + crop_height)).save(
            output, format="JPEG", quality=90, optimize=True
        )
        with Image.open(output) as check:
            check.verify()
        return {
            "viewport": viewport,
            "view": "lower",
            "filename": output.name,
            "source_top_px": top,
            "scrollable_height_px": max_scroll,
            "capture_target": "distinct viewport crop at 75% of the full-page scroll range, shifted to avoid the mid crop",
            "width": expected_width,
            "height": crop_height,
            "bytes": output.stat().st_size,
        }


def _compose_mid_lower(mid_path: Path, lower_path: Path, output: Path, viewport: str) -> dict:
    """Pack two labeled page views into one guest-upload attachment."""
    band_height = 42
    gap = 10
    with Image.open(mid_path) as mid_image, Image.open(lower_path) as lower_image:
        mid = mid_image.convert("RGB")
        lower = lower_image.convert("RGB")
        if mid.width != lower.width:
            raise ValueError(f"{viewport} mid/lower widths do not match")
        width = mid.width
        height = band_height * 2 + gap + mid.height + lower.height
        sheet = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(sheet)
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", 20)
        except OSError:
            font = ImageFont.load_default()
        y = 0
        for label, panel in (("MID-PAGE VIEW", mid), ("LOWER-PAGE VIEW", lower)):
            draw.rectangle((0, y, width, y + band_height), fill=(24, 39, 58))
            draw.text((14, y + 9), label, fill="white", font=font)
            y += band_height
            sheet.paste(panel, (0, y))
            y += panel.height + gap
        sheet.save(output, format="JPEG", quality=92, optimize=True)
        with Image.open(output) as check:
            check.verify()
    return {"viewport": viewport, "view": "mid_and_lower", "filename": output.name,
            "panel_views": ["mid", "lower"], "width": width, "height": height,
            "bytes": output.stat().st_size, "capture_target": "labeled vertical composite of two distinct viewport crops"}


def _prepare_site(repo_root: Path, site: dict, run_id: str, output_dir: Path) -> dict:
    site_id = str(site["site_id"])
    site_dir = output_dir / "sites" / site_id
    site_dir.mkdir(parents=True, exist_ok=False)
    run_key = f"score-exp-{run_id}-{site_id}"
    capture_id = f"{run_id}{site_id.replace('-', '')}"
    record = asyncio.run(capture_one(Namespace(
        run_key=run_key,
        run_id=capture_id,
        business_name=site["business_name"],
        website_url=site["website_url"],
        category="Visual scoring experiment",
        city="",
        output_root=Path("runs"),
        github_output=None,
    )))
    run_dir = Path("runs") / run_key
    prepared = subprocess.run([
        sys.executable,
        str(repo_root / "tools" / "prepare_chatgpt_visual_review.py"),
        "--run-dir", str(run_dir),
        "--candidate-id", record["candidate_id"],
        "--output-dir", str(site_dir),
    ], cwd=repo_root, text=True, capture_output=True, timeout=300)
    if prepared.returncode != 0:
        raise RuntimeError(f"Could not prepare four-view packet for {site_id}: {prepared.stderr[-1500:]}")

    candidate = load_candidate(run_dir, record["candidate_id"])
    mid_positions = {}
    context_path = site_dir / "candidate-context.json"
    context = json.loads(context_path.read_text(encoding="utf-8"))
    for item in context["screenshots"]:
        if item["view"] == "mid":
            mid_positions[item["viewport"]] = int(item.get("source_top_px") or 0)
    standard_digests = {name: hashlib.sha256((site_dir / name).read_bytes()).hexdigest()
                        for name in STANDARD_FILES}
    duplicate_standard_groups = []
    seen_standard = {}
    for name, digest in standard_digests.items():
        if digest in seen_standard:
            duplicate_standard_groups.append([seen_standard[digest], name])
        else:
            seen_standard[digest] = name

    lower_records = []
    six_view_error = None
    try:
        for viewport, filename in (("desktop", "desktop_lower.jpg"), ("mobile", "mobile_lower.jpg")):
            screenshot = (candidate.get("screenshots") or {}).get(viewport) or {}
            source = resolve_screenshot(screenshot.get("path") or "", run_dir)
            if source is None:
                raise FileNotFoundError(f"Missing full-page {viewport} screenshot for {site_id}")
            lower_records.append(_crop_lower(source, site_dir / filename, viewport, mid_positions[viewport]))

        lower_digests = {name: hashlib.sha256((site_dir / name).read_bytes()).hexdigest()
                         for name in LOWER_FILES}
        for name, digest in lower_digests.items():
            match = next((standard for standard, standard_digest in standard_digests.items()
                          if digest == standard_digest), None)
            if match:
                raise ValueError(f"{name} duplicates standard screenshot {match} for {site_id}")
        if lower_digests[LOWER_FILES[0]] == lower_digests[LOWER_FILES[1]]:
            raise ValueError(f"The two lower screenshots duplicate each other for {site_id}")
    except Exception as exc:
        six_view_error = f"{type(exc).__name__}: {exc}"[:800]
        lower_records = []
        for name in LOWER_FILES:
            (site_dir / name).unlink(missing_ok=True)

    if lower_records:
        desktop_composite = _compose_mid_lower(site_dir / "desktop_mid.jpg", site_dir / "desktop_lower.jpg",
                                               site_dir / "desktop_mid_lower.jpg", "desktop")
        mobile_composite = _compose_mid_lower(site_dir / "mobile_mid.jpg", site_dir / "mobile_lower.jpg",
                                              site_dir / "mobile_mid_lower.jpg", "mobile")
        context["screenshots"].extend(lower_records)
        context["visual_view_count"] = 6
        context["guest_upload_attachments_for_six_views"] = [
            "desktop_top.jpg", "desktop_mid_lower.jpg", "mobile_top.jpg", "mobile_mid_lower.jpg"]
        context["composite_attachments"] = [desktop_composite, mobile_composite]
        context_path.write_text(json.dumps(context, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        input_manifest_path = site_dir / "input-manifest.json"
        input_manifest = json.loads(input_manifest_path.read_text(encoding="utf-8"))
        input_manifest["context"] = context
        input_manifest.setdefault("images", []).extend(lower_records + [desktop_composite, mobile_composite])
        input_manifest_path.write_text(json.dumps(input_manifest, ensure_ascii=False, indent=2) + "\n",
                                       encoding="utf-8")

    four_instructions = (site_dir / "instructions.txt").read_text(encoding="utf-8")
    four_prompt = (site_dir / "prompt.txt").read_text(encoding="utf-8")
    six_instructions = four_instructions
    (site_dir / "instructions_4.txt").write_text(four_instructions, encoding="utf-8")
    (site_dir / "prompt_4.txt").write_text(four_prompt, encoding="utf-8")
    if lower_records:
        six_instructions = four_instructions.replace(
            "Use only desktop_top.jpg, desktop_mid.jpg, mobile_top.jpg, mobile_mid.jpg and the supplied structured script audit;",
            "Use only desktop_top.jpg, desktop_mid_lower.jpg, mobile_top.jpg, mobile_mid_lower.jpg and the supplied structured script audit. The mid_lower files each contain two labeled panels: a mid-page crop followed by a lower-page crop; assess six visible views across these four attachments.",
        ).replace(
            "Desktop mid observations:\n- <one observation tied to desktop_mid.jpg and page-flow evidence>",
            "Desktop mid observations:\n- <one observation tied to the MID-PAGE VIEW panel in desktop_mid_lower.jpg>\n"
            "Desktop lower observations:\n- <one observation tied to the LOWER-PAGE VIEW panel in desktop_mid_lower.jpg>",
        ).replace(
            "Mobile mid observations:\n- <one observation tied to mobile_mid.jpg and page-flow evidence>",
            "Mobile mid observations:\n- <one observation tied to the MID-PAGE VIEW panel in mobile_mid_lower.jpg>\n"
            "Mobile lower observations:\n- <one observation tied to the LOWER-PAGE VIEW panel in mobile_mid_lower.jpg>",
        ).replace("four supplied screenshots", "six labeled screenshot panels in four supplied attachments")
        six_instructions = six_instructions.replace(
            "<summary of both desktop views>", "<summary of desktop top, mid, and lower views>"
        ).replace("<summary of both mobile views>", "<summary of mobile top, mid, and lower views>")
        if "desktop_mid_lower.jpg" not in six_instructions or "Desktop lower observations:" not in six_instructions:
            raise RuntimeError("Could not adapt the production rubric instructions for six views")
        six_prompt = ("Assess the six labeled screenshot panels contained in four attached images under the rubric. "
                      "Read both the MID-PAGE VIEW and LOWER-PAGE VIEW panels in desktop_mid_lower.jpg and "
                      "mobile_mid_lower.jpg as separate page views. Match each panel to its viewport, cite the "
                      "specific panel in observations, and use structured context.script_audit only for "
                      "broken_images and interactions. Return the required labeled text only, with no score or verdict.")
        (site_dir / "instructions_6.txt").write_text(six_instructions, encoding="utf-8")
        (site_dir / "prompt_6.txt").write_text(six_prompt, encoding="utf-8")

    return {"site_id": site_id, "candidate_id": record["candidate_id"], "capture_run_key": run_key,
            "site_check_status": record.get("site_check_status"),
            "screenshot_count": 6 if lower_records else 4,
            "six_view_eligible": bool(lower_records),
            "six_view_exclusion_reason": six_view_error,
            "duplicate_standard_screenshots": duplicate_standard_groups}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--pilot-site", default="all",
                        choices=["all", "balanced"] + [f"site-{index:02d}" for index in range(1, 10)],
                        help="Capture all sites, the balanced High/Medium/Pass pilot cohort, or one site")
    parser.add_argument("--pilot-condition", default="all",
                        choices=["all", "baseline_4", "baseline_6", "rubric_4",
                                 "rubric_6", "fewshot_4", "fewshot_6"])
    args = parser.parse_args()

    if not args.run_id.isalnum() or len(args.run_id) > 18:
        parser.error("run-id must be 1–18 alphanumeric characters")
    repo_root = Path(__file__).resolve().parents[1]
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=False)
    sites = json.loads(args.manifest.read_text(encoding="utf-8"))
    if not isinstance(sites, list) or len(sites) != 9:
        parser.error("the pilot manifest must contain exactly nine sites")
    site_ids = [item.get("site_id") for item in sites]
    if len(set(site_ids)) != 9 or any(not str(site_id).startswith("site-") for site_id in site_ids):
        parser.error("site IDs must be unique and anonymized (site-XX)")

    balanced_site_ids = {"site-01", "site-03", "site-04"}
    sites_to_capture = sites
    if args.pilot_site == "balanced":
        sites_to_capture = [site for site in sites if site.get("site_id") in balanced_site_ids]
    elif args.pilot_site != "all":
        sites_to_capture = [site for site in sites if site.get("site_id") == args.pilot_site]
        if not sites_to_capture:
            parser.error(f"pilot site {args.pilot_site} is not present in the manifest")

    results = []
    failures = []
    for site in sites_to_capture:
        try:
            results.append(_prepare_site(repo_root, site, args.run_id, output_dir))
        except Exception as exc:
            failures.append({"site_id": site["site_id"],
                             "error": f"{type(exc).__name__}: {exc}"[:800]})
    conditions = ["baseline_4", "baseline_6", "rubric_4", "rubric_6", "fewshot_4", "fewshot_6"]
    matrix_rows = []
    for item in results:
        for prompt in ("baseline", "rubric", "fewshot"):
            matrix_rows.append({"site_id": item["site_id"], "condition": f"{prompt}_4"})
            if item["six_view_eligible"]:
                matrix_rows.append({"site_id": item["site_id"], "condition": f"{prompt}_6"})
    if args.pilot_site not in {"all", "balanced"}:
        matrix_rows = [row for row in matrix_rows if row["site_id"] == args.pilot_site]
    if args.pilot_condition != "all":
        matrix_rows = [row for row in matrix_rows if row["condition"] == args.pilot_condition]
    if not matrix_rows:
        parser.error("pilot site/condition selection produced no review jobs")
    manifest = {"run_id": args.run_id, "sites": results,
                "conditions": conditions,
                "six_view_eligible_site_ids": [item["site_id"] for item in results if item["six_view_eligible"]],
                "replicates_per_condition": 3,
                "pilot_site": args.pilot_site,
                "pilot_condition": args.pilot_condition,
                "human_labels_included": False,
                "capture_failures": failures}
    (output_dir / "experiment-capture-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.github_output:
        matrix = {"include": matrix_rows}
        with args.github_output.open("a", encoding="utf-8") as output:
            output.write("matrix=" + json.dumps(matrix, separators=(",", ":")) + "\n")
    print(json.dumps({"sites_captured": len(results), "four_view_sites": len(results),
                      "six_view_sites": len(manifest["six_view_eligible_site_ids"]),
                      "conditions": conditions, "capture_failures": failures,
                      "six_view_exclusions": [item for item in results if not item["six_view_eligible"]],
                      "replicates_per_condition": 3, "review_jobs": len(matrix_rows),
                      "human_labels_included": False}, indent=2))
    if failures or len(results) != len(sites_to_capture):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
