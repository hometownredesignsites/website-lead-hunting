#!/usr/bin/env python3
"""Replay the v9.15 supplemental cue on the confirmed 11-site local control."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT.parent
OPS = WORK / "website-lead-hunting-operations-nim-testing"
BASE = OPS / "scores/nim-visual-calibration/2026-12-05/lead_finder_pending/development_v9_lower_views"
INPUTS = BASE / "inputs/local_v6"
CUES = BASE / "results/focused_card_density_v9_17_local_v6"
LOCAL_RESULTS = BASE / "results/local_v6/47599792571"
OUT = CUES / "local_control_v9_17_replay.json"

def main() -> None:
    labels = json.loads((INPUTS / "human_labels.json").read_text(encoding="utf-8"))
    rows = []
    for candidate_id, record in labels.items():
        prior = json.loads((LOCAL_RESULTS / f"{candidate_id}.json").read_text(encoding="utf-8"))
        cue = json.loads((CUES / f"{candidate_id}.json").read_text(encoding="utf-8"))
        before = prior["verdict"]
        after = "medium" if cue["choice"] == "yes" and before == "pass" else before
        rows.append({"candidate_id": candidate_id, "human_label": record["human_label"],
                     "v9_14_github_verdict": before, "service_card_density": cue["choice"],
                     "v9_15_replayed_verdict": after,
                     "match": after == record["human_label"]})
    summary = {"method_version": "visual-only-v9.17-replay", "local_baseline": "GitHub v9.16",
               "candidate_count": len(rows), "agreement": f"{sum(row['match'] for row in rows)}/{len(rows)}",
               "new_floor": "service_card_density yes -> at least Medium", "all_results": rows,
               "note": "Three independent, focused cue answers were summarized by majority on each archived input; no human labels were sent to NIM."}
    OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Local control: {summary['agreement']}")
    for row in rows:
        print(f"{row['candidate_id']}: cue={row['service_card_density']}; replay={row['v9_15_replayed_verdict']}; match={row['match']}")

if __name__ == "__main__":
    main()
