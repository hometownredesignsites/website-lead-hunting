#!/usr/bin/env python3
"""Create desktop/mobile bottom-of-page crops for the NIM visual assessment."""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image

from prepare_chatgpt_visual_review import load_candidate, resolve_screenshot


HEIGHTS = {"desktop": 900, "mobile": 844}


def prepare(run_dir: Path, candidate_id: str, output_dir: Path) -> list[Path]:
    candidate = load_candidate(run_dir, candidate_id)
    output_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    for viewport, crop_height in HEIGHTS.items():
        saved = ((candidate.get("screenshots") or {}).get(viewport) or {}).get("path")
        source = resolve_screenshot(saved, run_dir) if saved else None
        if source is None:
            raise FileNotFoundError(f"Saved {viewport} screenshot is unavailable for NIM supplemental capture.")
        with Image.open(source) as image:
            if image.width < 280 or image.height < 280:
                raise ValueError(f"Saved {viewport} screenshot is below NIM's minimum image dimensions.")
            height = min(crop_height, image.height)
            top = max(0, image.height - height)
            target = output_dir / f"{viewport}_bottom.jpg"
            image.crop((0, top, image.width, top + height)).convert("RGB").save(
                target, format="JPEG", quality=90, optimize=True
            )
        outputs.append(target)
    return outputs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    paths = prepare(args.run_dir, args.candidate_id, args.output_dir)
    print("\n".join(str(path) for path in paths))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
