#!/usr/bin/env python3
"""Probe supplemental visual cues on private screenshot cohorts."""
from __future__ import annotations

import base64
import argparse
import json
import os
import sys
import time
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import nim_visual_review  # noqa: E402

OPS = ROOT.parent / "website-lead-hunting-operations-nim-testing"
BASE = OPS / "scores/nim-visual-calibration/2026-12-05/lead_finder_pending/development_v9_lower_views"
VIEWS_SEVEN = ("desktop_top", "desktop_mid", "desktop_lower", "mobile_top", "mobile_mid", "mobile_lower", "desktop_scroll")
VIEWS_SIX = VIEWS_SEVEN[:-1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", type=Path, default=BASE / "inputs/lead_finder")
    parser.add_argument("--output-dir", type=Path, default=BASE / "results/supplemental_v9_16")
    parser.add_argument("--focused-card-replicates", type=int, default=0,
                        help="Run a repeated one-question card cue instead of the full supplemental question set.")
    args = parser.parse_args()
    key_path = Path(r"C:\Users\bspilker\Documents\nvidia-api2.txt")
    os.environ["NVIDIA_NIM_API_KEY"] = key_path.read_text(encoding="utf-8").strip()
    api_key = os.environ["NVIDIA_NIM_API_KEY"]
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for folder in sorted(args.input_dir.iterdir()):
        if not folder.is_dir() or not (folder / "candidate.json").is_file():
            continue
        out_path = args.output_dir / f"{folder.name}.json"
        if out_path.is_file():
            prior = json.loads(out_path.read_text(encoding="utf-8"))
            print(f"{folder.name}: {prior['choice']} (saved)")
            continue
        candidate = json.loads((folder / "candidate.json").read_text(encoding="utf-8"))
        manifest_path = folder / "input-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {"images": []}
        views = tuple(name for name in VIEWS_SEVEN if (folder / f"{name}.jpg").is_file())
        if not views:
            raise FileNotFoundError(f"No supported screenshots found in {folder}")
        refs, assets = {}, {}
        for name in views:
            with Image.open(folder / f"{name}.jpg") as source:
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((1568, 1568), Image.Resampling.LANCZOS)
                out = BytesIO()
                image.save(out, format="JPEG", quality=86, optimize=True, progressive=False)
            ref = f"{name}-probe"
            refs[name] = ref
            assets[ref] = {"data_base64": base64.b64encode(out.getvalue()).decode("ascii")}
        state = {
            "business": candidate.get("business_name"),
            "website": candidate.get("website"),
            "screenshots": refs,
            "page_flow_context": "visually evaluate supplied page views only",
        }
        if args.focused_card_replicates:
            responses, usage_parts = [], []
            for replicate in range(1, args.focused_card_replicates + 1):
                for attempt in range(6):
                    try:
                        cue, usage_part = nim_visual_review.request_nim_service_card_density(api_key, state, assets)
                        break
                    except (RuntimeError, OSError) as exc:
                        message = str(exc).casefold()
                        retryable = (isinstance(exc, OSError) or "connection" in message or "timeout" in message
                                     or any(f"http {code}" in message for code in (429, 500, 502, 503, 504)))
                        if not retryable or attempt == 5:
                            raise
                        time.sleep(min(30 * (attempt + 1), 120))
                responses.append({"replicate": replicate, **cue})
                usage_parts.append(usage_part)
            yes_count = sum(item["choice"] == "yes" for item in responses)
            no_count = sum(item["choice"] == "no" for item in responses)
            choice = "yes" if yes_count > len(responses) / 2 else "no" if no_count > len(responses) / 2 else "unclear"
            evidence = " ".join(item["evidence"] for item in responses if item["choice"] == choice)
            usage = {key: sum(part.get(key, 0) for part in usage_parts if isinstance(part.get(key), (int, float)))
                     for key in {k for part in usage_parts for k in part if isinstance(part.get(k), (int, float))}}
            out_path.write_text(json.dumps({
                "candidate_id": folder.name,
                "business_name": candidate.get("business_name"),
                "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
                "probe": "focused_service_card_density",
                "choice": choice,
                "evidence": evidence,
                "replicates": responses,
                "usage": usage,
                "human_labels_sent_to_model": False,
                "views_used": list(views),
            }, indent=2) + "\n", encoding="utf-8")
            print(f"{folder.name}: focused service_card_density={choice} ({yes_count} yes / {no_count} no)")
            continue
        for attempt in range(6):
            try:
                cues, usage = nim_visual_review.request_nim_calibration_cues(api_key, state, assets)
                break
            except (RuntimeError, OSError) as exc:
                message = str(exc).casefold()
                retryable = (isinstance(exc, OSError) or "connection" in message or "timeout" in message
                             or any(f"http {code}" in message for code in (429, 500, 502, 503, 504)))
                if not retryable or attempt == 5:
                    raise
                time.sleep(min(30 * (attempt + 1), 120))
        out_path.write_text(json.dumps({
            "candidate_id": folder.name,
            "business_name": candidate.get("business_name"),
            "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "probe": "service_card_density",
            "choice": cues["service_card_density"]["choice"],
            "evidence": cues["service_card_density"].get("evidence", ""),
            "all_supplemental_cues": cues,
            "usage": usage,
            "human_labels_sent_to_model": False,
            "views_used": list(views),
        }, indent=2) + "\n", encoding="utf-8")
        print(f"{folder.name}: service_card_density={cues['service_card_density']['choice']}")
    os.environ.pop("NVIDIA_NIM_API_KEY", None)


if __name__ == "__main__":
    main()
