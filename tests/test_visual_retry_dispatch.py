import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from dispatch_due_visual_review_retries import dispatch_group


class VisualRetryDispatchTests(unittest.TestCase):
    def test_retry_dispatch_reuses_prior_run_captures_and_forces_nim(self):
        with patch("dispatch_due_visual_review_retries.api_request", return_value=(204, {})) as api:
            dispatch_group("token", "owner/repo", "git-chatgpt", {
                "run_key": "run-key",
                "source_lead_hunt_run_id": "12345",
                "automatic_retry_round": 1,
                "candidate_ids": ["candidate-1"],
                "retry_request_id": "a" * 24,
                "city_campaign_key": "",
                "retry_source_review_run_id": "67890",
            })

        payload = api.call_args.args[2]
        self.assertEqual(payload["inputs"]["retry_source_review_run_id"], "67890")
        self.assertIs(payload["inputs"]["SkipNimOnHigh"], False)


if __name__ == "__main__":
    unittest.main()
