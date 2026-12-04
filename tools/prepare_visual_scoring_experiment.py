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

from PIL import Image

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
    lower_records = []
    for viewport, filename in (("desktop", "desktop_lower.jpg"), ("mobile", "mobile_lower.jpg")):
        screenshot = (candidate.get("screenshots") or {}).get(viewport) or {}
        source = resolve_screenshot(screenshot.get("path") or "", run_dir)
        if source is None:
            raise FileNotFoundError(f"Missing full-page {viewport} screenshot for {site_id}")
        lower_records.append(_crop_lower(source, site_dir / filename, viewport, mid_positions[viewport]))
    image_digests = {}
    for name in STANDARD_FILES + LOWER_FILES:
        digest = hashlib.sha256((site_dir / name).read_bytes()).hexdigest()
        if digest in image_digests:
            raise ValueError(f"{name} duplicates {image_digests[digest]} for {site_id}")
        image_digests[digest] = name

    context["screenshots"].extend(lower_records)
    context_path.write_text(json.dumps(context, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    input_manifest_path = site_dir / "input-manifest.json"
    input_manifest = json.loads(input_manifest_path.read_text(encoding="utf-8"))
    input_manifest["context"] = context
    input_manifest.setdefault("images", []).extend(lower_records)
    input_manifest_path.write_text(json.dumps(input_manifest, ensure_ascii=False, indent=2) + "\n",
                                   encoding="utf-8")

    four_instructions = (site_dir / "instructions.txt").read_text(encoding="utf-8")
    four_prompt = (site_dir / "prompt.txt").read_text(encoding="utf-8")
    six_instructions = four_instructions
    six_instructions = six_instructions.replace(
        "Use only desktop_top.jpg, desktop_mid.jpg, mobile_top.jpg, mobile_mid.jpg and the supplied structured script audit;",
        "Use only desktop_top.jpg, desktop_mid.jpg, mobile_top.jpg, mobile_mid.jpg, desktop_lower.jpg, mobile_lower.jpg and the supplied structured script audit;",
    )
    six_instructions = six_instructions.replace(
        "for each visual factor cite the screenshot/view and concrete user impact",
        "for each visual factor cite the screenshot/view and concrete user impact",
    )
    six_instructions = six_instructions.replace(
        "Desktop observations:\n- <summary of both desktop views>\nMobile observations:\n- <summary of both mobile views>",
        "Desktop lower observations:\n- <one observation tied to desktop_lower.jpg>\n"
        "Mobile lower observations:\n- <one observation tied to mobile_lower.jpg>\n"
        "Desktop observations:\n- <summary of the desktop views>\nMobile observations:\n- <summary of the mobile views>",
    )
    six_instructions = six_instructions.replace("four screenshots", "six screenshots")
    if "desktop_lower.jpg" not in six_instructions or "Desktop lower observations:" not in six_instructions:
        raise RuntimeError("Could not adapt the production rubric instructions for six views")
    six_prompt = four_prompt.replace("four attached screenshots", "six attached screenshots")
    six_prompt = six_prompt.replace("the four supplied screenshots", "the six supplied screenshots")
    six_prompt += " Include desktop_lower.jpg and mobile_lower.jpg as additional page evidence.\n"

    (site_dir / "instructions_4.txt").write_text(four_instructions, encoding="utf-8")
    (site_dir / "prompt_4.txt").write_text(four_prompt, encoding="utf-8")
    (site_dir / "instructions_6.txt").write_text(six_instructions, encoding="utf-8")
    (site_dir / "prompt_6.txt").write_text(six_prompt, encoding="utf-8")
    return {"site_id": site_id, "candidate_id": record["candidate_id"], "capture_run_key": run_key,
            "site_check_status": record.get("site_check_status"), "screenshot_count": 6}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--github-output", type=Path)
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

    results = []
    failures = []
    for site in sites:
        try:
            results.append(_prepare_site(repo_root, site, args.run_id, output_dir))
        except Exception as exc:
            failures.append({"site_id": site["site_id"],
                             "error": f"{type(exc).__name__}: {exc}"[:800]})
    manifest = {"run_id": args.run_id, "sites": results,
                "conditions": ["baseline_4", "baseline_6", "rubric_4", "rubric_6", "fewshot_4", "fewshot_6"],
                "replicates_per_condition": 3,
                "human_labels_included": False,
                "capture_failures": failures}
    (output_dir / "experiment-capture-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.github_output:
        matrix = {"site_id": [item["site_id"] for item in results], "condition": manifest["conditions"]}
        with args.github_output.open("a", encoding="utf-8") as output:
            output.write("matrix=" + json.dumps(matrix, separators=(",", ":")) + "\n")
    print(json.dumps({"sites_captured": len(results), "conditions": len(manifest["conditions"]),
                      "capture_failures": failures,
                      "replicates_per_condition": 3, "review_jobs": len(results) * len(manifest["conditions"]),
                      "human_labels_included": False}, indent=2))
    if not results:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
