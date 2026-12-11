import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from visual_replicate_aggregation import choose_aggregate_score, pervasive_dated_identity_summary


class PervasiveDatedIdentityTests(unittest.TestCase):
    def review(self, evidence):
        return {"factor_assessments": {"design_freshness": {
            "state": "assessed", "evidence": evidence,
        }}}

    def test_bongo_boy_chatgpt_inventories_meet_shared_high_floor(self):
        reviews = [
            self.review(
                "Dated patterns: patterned decorative header graphics and dated logo treatment; "
                "traditional/decorative display lettering and serif heading typography; "
                "compact legacy-style navigation and controls; dimensional 3D/cartoon illustration "
                "treatment; Major areas: header/navigation; hero; main content; footer/contact"
            ),
            self.review(
                "Dated patterns: dated logo/graphics and decorative header artwork; "
                "gradient/gloss/3D treatment in central illustration; traditional/decorative typography; "
                "dated compact navigation styling; Major areas: header/navigation; hero; main content"
            ),
            self.review(
                "Dated patterns: traditional/decorative typography in the school wordmark; "
                "dated stick-figure logo and musician graphics; glossy gradient and raised 3D lettering "
                "treatment; Major areas: header/navigation; main content"
            ),
        ]
        result = pervasive_dated_identity_summary(reviews)
        self.assertTrue(result["applied"])
        self.assertEqual(result["qualifying_replicates"], [1, 2, 3])

    def test_nim_structured_inventories_meet_shared_high_floor(self):
        inventory = (
            "Dated patterns: glossy/3D logo treatment; traditional/decorative typography; "
            "rigid/legacy layout; Major areas: header/navigation; hero; main content"
        )
        result = pervasive_dated_identity_summary([self.review(inventory) for _ in range(3)])
        self.assertTrue(result["applied"])
        self.assertEqual(result["qualifying_replicates"], [1, 2, 3])

    def test_two_confirmations_still_require_three_available_replicates(self):
        evidence = (
            "Dated patterns: gradient/gloss/3D treatment; dated logo/graphics; "
            "traditional typography; Major areas: header/navigation; main content"
        )
        result = pervasive_dated_identity_summary([self.review(evidence), self.review(evidence)])
        self.assertFalse(result["applied"])
        self.assertEqual(result["qualifying_replicates"], [1, 2])

    def test_30_point_discrepancy_uses_highest_replicate_when_its_evidence_is_specific(self):
        winner = {
            "scorecard_validation_status": "valid",
            "visual_opportunity_score": 80,
            "factor_assessments": {"image_quality": {
                "state": "assessed", "source": "screenshots",
                "evidence": ("The mobile_mid screenshot shows a visibly pixelated project photo "
                             "with a poor crop in the portfolio area, weakening trust in the work."),
            }},
            "score_calibration": {"factor_points": {"image_quality": {"points": 50}}},
        }
        other = {"scorecard_validation_status": "valid", "visual_opportunity_score": 50}

        result = choose_aggregate_score([winner, other, other])

        self.assertEqual(result["range"], 30)
        self.assertTrue(result["disagreement_triggered"])
        self.assertTrue(result["override_applied"])
        self.assertEqual(result["score"], 80)
        self.assertEqual(result["selected_replicate"], 1)
        self.assertEqual(result["method"], "highest_valid_replicate_on_range_gte_30")


if __name__ == "__main__":
    unittest.main()
