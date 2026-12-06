#!/usr/bin/env python3
"""Replay v9.13 model outputs with the validated v9.14 visual cue floor."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from run_nim_calibration_experiment import apply_v9_floors  # noqa: E402

OPS = ROOT.parent / "website-lead-hunting-operations-nim-testing"
BASE = OPS / "scores/nim-visual-calibration/2026-12-05/lead_finder_pending/development_v9_lower_views"
SOURCE = BASE / "results/lead_finder_v9_13"
PROBES = BASE / "results/supplemental_v9_14"
INPUTS = BASE / "inputs/lead_finder"
DEST = BASE / "results/lead_finder_v9_14"


def main() -> None:
    labels = json.loads((INPUTS / "human_labels.json").read_text(encoding="utf-8"))
    DEST.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in sorted(SOURCE.glob("*.json")):
        if path.name == "run_summary.json":
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        probe = json.loads((PROBES / path.name).read_text(encoding="utf-8"))
        result["supplemental_calibration_cues"]["dated_service_icon_grid"] = {
            "choice": probe["choice"], "evidence": probe["evidence"]
        }
        # Preserve the original primary-model score for a truthful audit trail.
        original_score_before_floors = (result.get("calibration") or {}).get("score_before_floors")
        candidate = json.loads((INPUTS / path.stem / "candidate.json").read_text(encoding="utf-8"))
        manifest = json.loads((INPUTS / path.stem / "input-manifest.json").read_text(encoding="utf-8"))
        result = apply_v9_floors(result, manifest, str(candidate.get("hero_media_status") or "unknown"))
        result["calibration"]["score_before_floors"] = original_score_before_floors
        result["method_version"] = "visual-only-v9.14"
        result["calibration_cues"]["supplemental_probe"] = "dated_service_icon_grid"
        DEST.joinpath(path.name).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        expected = labels[path.stem]["human_label"]
        rows.append({"candidate_id": path.stem, "human_label": expected,
                     "nim_verdict": result["verdict"], "nim_score": result["score"],
                     "match": expected == result["verdict"]})
        print(f"{path.stem}: human={expected}; NIM={result['verdict']} ({result['score']}); match={expected == result['verdict']}")
    correct = sum(row["match"] for row in rows)
    summary = {"method": "visual-only-v9-experiment", "method_version": "visual-only-v9.14",
               "human_labels_sent_to_model": False, "replicates_per_candidate": 3,
               "candidate_count": len(rows), "agreement": f"{correct}/{len(rows)}",
               "dated_service_icon_grid_probe_count": len(rows), "results": rows}
    DEST.joinpath("run_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Cohort agreement: {correct}/{len(rows)}")


if __name__ == "__main__":
    main()
