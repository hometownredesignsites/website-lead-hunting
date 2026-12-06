#!/usr/bin/env python3
"""Replay GitHub v9.16 Lead Finder scores with focused three-answer consensus."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from run_nim_calibration_experiment import apply_v9_floors  # noqa: E402

OPS = ROOT.parent / "website-lead-hunting-operations-nim-testing"
BASE = OPS / "scores/nim-visual-calibration/2026-12-05/lead_finder_pending/development_v9_lower_views"
SOURCE = BASE / "results/lead_finder/47599794574"
PROBES = BASE / "results/focused_card_density_v9_17"
INPUTS = BASE / "inputs/lead_finder"
DEST = BASE / "results/replayed_lead_finder_v9_17"


def main() -> None:
    labels = json.loads((INPUTS / "human_labels.json").read_text(encoding="utf-8"))
    DEST.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in sorted(SOURCE.glob("*.json")):
        if path.name == "run_summary.json":
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        probe = json.loads((PROBES / path.name).read_text(encoding="utf-8"))
        result["supplemental_calibration_cues"]["service_card_density"] = {
            "choice": probe["choice"], "evidence": probe["evidence"]
        }
        original_score_before_floors = (result.get("calibration") or {}).get("score_before_floors")
        candidate = json.loads((INPUTS / path.stem / "candidate.json").read_text(encoding="utf-8"))
        manifest = json.loads((INPUTS / path.stem / "input-manifest.json").read_text(encoding="utf-8"))
        result = apply_v9_floors(result, manifest, str(candidate.get("hero_media_status") or "unknown"))
        result["calibration"]["score_before_floors"] = original_score_before_floors
        result["method_version"] = "visual-only-v9.17-replay"
        result["calibration_cues"]["supplemental_probe"] = "service_card_density"
        DEST.joinpath(path.name).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        expected = labels[path.stem]["human_label"]
        rows.append({"candidate_id": path.stem, "human_label": expected,
                     "nim_verdict": result["verdict"], "nim_score": result["score"],
                     "service_card_density": probe["choice"], "match": expected == result["verdict"]})
        print(f"{path.stem}: human={expected}; card cue={probe['choice']}; NIM={result['verdict']} ({result['score']}); match={expected == result['verdict']}")
    correct = sum(row["match"] for row in rows)
    summary = {"method_version": "visual-only-v9.17-replay", "human_labels_sent_to_model": False,
               "candidate_count": len(rows), "agreement": f"{correct}/{len(rows)}", "results": rows}
    DEST.joinpath("run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Lead Finder cohort agreement: {correct}/{len(rows)}")


if __name__ == "__main__":
    main()
