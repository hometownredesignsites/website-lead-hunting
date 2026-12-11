import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from restore_visual_review_replicates import restore
from visual_review_replicate_store import (
    assessment_key,
    capture_fingerprint,
    save_successful_replicate,
)


class VisualRetryReplicateReuseTests(unittest.TestCase):
    def write_captures(self, directory: Path, marker: bytes = b"capture") -> None:
        directory.mkdir(parents=True, exist_ok=True)
        for name in ("desktop_top.jpg", "desktop_mid.jpg", "mobile_top.jpg", "mobile_mid.jpg"):
            (directory / name).write_bytes(marker + name.encode())

    def test_retry_reuses_only_successes_with_the_same_capture_fingerprint(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            private_repo = root / "private"
            captures = root / "captures"
            attempt_root = root / "attempts"
            self.write_captures(captures)
            context = {"candidate_id": "candidate-1", "website_url": "https://example.com/"}
            fingerprint = capture_fingerprint(captures)
            assessment_id = assessment_key(
                provider="ChatGPT", context=context, source_run_key="run-key",
                source_run_id="12345", capture_hash=fingerprint,
            )
            for replicate in (1, 2):
                result = {"status": "passed", "scorecard_validation_status": "valid",
                          "review": {"candidate_id": "candidate-1",
                                     "scorecard_validation_status": "valid",
                                     "visual_opportunity_score": 100, "site_outcome": "high"}}
                save_successful_replicate(
                    private_repo, assessment_id=assessment_id, provider="ChatGPT",
                    candidate_id="candidate-1", source_run_key="run-key", source_run_id="12345",
                    capture_hash=fingerprint, replicate=replicate, result=result,
                    attempt_status={"status": "passed"},
                )

            restored = restore(
                private_repo=private_repo, provider="ChatGPT", candidate_context=context,
                source_run_key="run-key", source_run_id="12345",
                capture_directory=captures, attempt_root=attempt_root,
            )

            self.assertEqual(restored["reused_replicates"], [1, 2])
            self.assertEqual(restored["missing_replicates"], [3])
            self.assertTrue(json.loads((attempt_root / "1" / "attempt-status.json").read_text())[
                "reused_from_prior_workflow"
            ])

    def test_retry_does_not_reuse_replicates_when_any_capture_changed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            private_repo = root / "private"
            captures = root / "captures"
            attempt_root = root / "attempts"
            self.write_captures(captures)
            context = {"candidate_id": "candidate-1", "website_url": "https://example.com/"}
            old_fingerprint = capture_fingerprint(captures)
            assessment_id = assessment_key(
                provider="ChatGPT", context=context, source_run_key="run-key",
                source_run_id="12345", capture_hash=old_fingerprint,
            )
            result = {"status": "passed", "scorecard_validation_status": "valid",
                      "review": {"candidate_id": "candidate-1",
                                 "scorecard_validation_status": "valid",
                                 "visual_opportunity_score": 80, "site_outcome": "high"}}
            save_successful_replicate(
                private_repo, assessment_id=assessment_id, provider="ChatGPT",
                candidate_id="candidate-1", source_run_key="run-key", source_run_id="12345",
                capture_hash=old_fingerprint, replicate=1, result=result,
                attempt_status={"status": "passed"},
            )
            (captures / "mobile_mid.jpg").write_bytes(b"new screenshot")

            restored = restore(
                private_repo=private_repo, provider="ChatGPT", candidate_context=context,
                source_run_key="run-key", source_run_id="12345",
                capture_directory=captures, attempt_root=attempt_root,
            )

            self.assertEqual(restored["reused_replicates"], [])
            self.assertEqual(restored["missing_replicates"], [1, 2, 3])


if __name__ == "__main__":
    unittest.main()
