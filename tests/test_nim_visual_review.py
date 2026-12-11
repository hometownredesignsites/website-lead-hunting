import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from run_nim_visual_review import (
    apply_nim_fallback_calibration,
    build_effective_replicates,
    should_skip_nim,
)
from run_nim_calibration_experiment import apply_v9_floors
from nim_visual_review import design_freshness_evidence


class NimVisualReviewRoutingTests(unittest.TestCase):
    def test_design_freshness_keeps_structured_inventory_for_shared_floor(self):
        cue_answers = {"first": "yes", "second": "yes", "inventory": "yes"}
        cue_evidence = {
            "first": "A decorative logo appears at the top.",
            "second": "The layout feels old-fashioned.",
            "inventory": (
                "Dated patterns: glossy/3D logo treatment; traditional/decorative typography; "
                "rigid/legacy layout; Major areas: header/navigation; hero; main content"
            ),
        }
        evidence = design_freshness_evidence(
            cue_answers, cue_evidence, ["first", "second", "inventory"]
        )
        self.assertIn("Dated patterns:", evidence)
        self.assertIn("Major areas:", evidence)
        self.assertIn("rigid/legacy layout", evidence)

    def test_skip_requires_three_successful_high_chatgpt_replicates(self):
        result = {
            "status": "passed",
            "scorecard_validation_status": "valid",
            "replicate_count_required": 3,
            "replicates_completed": 3,
            "review": {"site_outcome": "high"},
        }
        all_high = {index: {"visual_verdict": "high"} for index in range(1, 4)}
        self.assertTrue(should_skip_nim(result, all_high, enabled=True))
        self.assertFalse(should_skip_nim(result, all_high, enabled=False))

        for changed_result, changed_slots in (
            ({**result, "replicates_completed": 2}, all_high),
            ({**result, "status": "retry-needed"}, all_high),
            (result, {1: all_high[1], 2: all_high[2]}),
            (result, {**all_high, 2: {"visual_verdict": "medium"}}),
        ):
            with self.subTest(result=changed_result, slots=changed_slots):
                self.assertFalse(should_skip_nim(changed_result, changed_slots, enabled=True))

    def test_nim_fills_only_missing_chatgpt_slot(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            review_dir = Path(temp_dir)
            for slot, score, verdict in ((1, 50, "medium"), (3, 0, "pass")):
                attempt_dir = review_dir / "attempts" / str(slot)
                attempt_dir.mkdir(parents=True)
                review = {
                    "candidate_id": "candidate-1",
                    "visual_opportunity_score": score,
                    "visual_verdict": verdict,
                    "scorecard_validation_status": "valid",
                    "provider": "ChatGPT",
                }
                (attempt_dir / "review-result.json").write_text(json.dumps({
                    "status": "passed", "review": review,
                }), encoding="utf-8")
                (attempt_dir / "attempt-status.json").write_text(json.dumps({
                    "status": "passed",
                }), encoding="utf-8")

            result = {"status": "retry-needed", "replicate_count_required": 3}
            nim = {"replicates": [{
                "replicate": 1,
                "scoring": {"score": 25, "verdict": "pass", "factors": {}, "factor_points": {}},
            }]}
            mixed, fallback_map = build_effective_replicates(review_dir, "candidate-1", result, nim)

            self.assertEqual(fallback_map, [{"slot": 2, "provider": "NIM", "nim_replicate": 1}])
            self.assertEqual(mixed["status"], "passed")
            self.assertEqual(mixed["replicates_completed"], 3)
            self.assertEqual(mixed["review"]["replicate_providers"], [
                {"replicate": 1, "provider": "ChatGPT"},
                {"replicate": 2, "provider": "NIM"},
                {"replicate": 3, "provider": "ChatGPT"},
            ])
            self.assertEqual(mixed["review"]["nim_fallback_slots"], fallback_map)

    def test_nim_consensus_floor_survives_mixed_replicate_aggregation(self):
        mixed = {"status": "passed", "site_outcome": "pass", "review": {
            "visual_opportunity_score": 35,
            "visual_verdict": "pass",
            "site_outcome": "pass",
        }}
        nim = {"calibration": {
            "score_before_floors": 35,
            "applied_low_medium_floors": ["repeated supporting imagery cue"],
        }}
        fallback_map = [{"slot": 2, "provider": "NIM", "nim_replicate": 1}]

        calibrated = apply_nim_fallback_calibration(mixed, nim, fallback_map)

        self.assertEqual(calibrated["review"]["visual_opportunity_score"], 50)
        self.assertEqual(calibrated["site_outcome"], "medium")
        self.assertTrue(calibrated["review"]["nim_fallback_calibration_floor"]["applied"])

    def test_verified_sticky_header_content_overlap_applies_high_floor(self):
        result = {
            "score": 0,
            "verdict": "pass",
            "replicates": [{"cue_answers": {}} for _ in range(3)],
            "supplemental_calibration_cues": {
                "visual_palette_overload": {"choice": "yes"},
                "sticky_navigation_overlap": {"choice": "no"},
            },
        }
        manifest = {"desktop_scroll_capture": {
            "sticky_content_overlap_count": 2,
            "sticky_content_overlaps": [
                {"tag": "p", "text": "Obscured paragraph"},
                {"tag": "h2", "text": "Covered heading"},
            ],
        }}

        calibrated = apply_v9_floors(result, manifest, "uncertain")

        self.assertEqual(calibrated["score"], 75)
        self.assertEqual(calibrated["verdict"], "high")
        self.assertTrue(calibrated["calibration"]["sticky_navigation_overlap_measured"])
        self.assertIn("harsh neon-on-dark palette combines with navigation overlap or repeated mobile clipping",
                      calibrated["calibration"]["applied_high_floors"])


if __name__ == "__main__":
    unittest.main()
