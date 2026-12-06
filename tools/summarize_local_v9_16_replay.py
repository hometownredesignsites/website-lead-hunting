#!/usr/bin/env python3
"""Record whether the v9.14 cue changes the confirmed 11-site local control."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT.parent
OPS = WORK / "website-lead-hunting-operations-nim-testing"
BASE = OPS / "scores/nim-visual-calibration/2026-12-05/lead_finder_pending/development_v9_lower_views"
INPUTS = BASE / "inputs/local_v6"
CUES = BASE / "results/supplemental_v9_14_local_v6"
LOCAL_RESULTS = WORK / "nim-lead-finder-additional-views/nim_local_v6_v9_6_control"
OUT = CUES / "local_control_v9_14_replay.json"

def main() -> None:
    labels = json.loads((INPUTS / "human_labels.json").read_text(encoding="utf-8"))
    rows = []
    for candidate_id, record in labels.items():
        prior = json.loads((LOCAL_RESULTS / f"{candidate_id}.json").read_text(encoding="utf-8"))
        cue = json.loads((CUES / f"{candidate_id}.json").read_text(encoding="utf-8"))
        before = prior["verdict"]
        after = "medium" if cue["choice"] == "yes" and before == "pass" else before
        rows.append({"candidate_id": candidate_id, "human_label": record["human_label"],
                     "v9_6_verdict": before, "dated_service_icon_grid": cue["choice"],
                     "v9_14_replayed_verdict": after,
                     "match": after == record["human_label"]})
    summary = {"method_version": "visual-only-v9.14", "local_baseline": "visual-only-v9.6",
               "candidate_count": len(rows), "agreement": f"{sum(row['match'] for row in rows)}/{len(rows)}",
               "new_floor": "yes -> at least Medium", "all_results": rows,
               "note": "The new cue was queried on each site's archived v9 input views; no human labels were sent to NIM."}
    OUT.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Local control: {summary['agreement']}")
    for row in rows:
        print(f"{row['candidate_id']}: cue={row['dated_service_icon_grid']}; replay={row['v9_14_replayed_verdict']}; match={row['match']}")

if __name__ == "__main__":
    main()
