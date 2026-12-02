#!/usr/bin/env python3
"""Restore validated replicate results from the private scoring repository."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from visual_review_replicate_store import (
    assessment_key,
    capture_fingerprint,
    load_successful_replicate,
)


def restore(*, private_repo: Path, provider: str, candidate_context: dict[str, Any],
            source_run_key: str, source_run_id: str, capture_directory: Path,
            attempt_root: Path, force_fresh: bool = False) -> dict[str, Any]:
    candidate_id = str(candidate_context.get("candidate_id") or "")
    website_url = str(candidate_context.get("website_url") or "")
    if not candidate_id or not website_url:
        raise ValueError("Candidate context must include candidate_id and website_url")

    capture_hash = capture_fingerprint(capture_directory)
    assessment_id = assessment_key(
        provider=provider,
        context=candidate_context,
        source_run_key=source_run_key,
        source_run_id=source_run_id,
        capture_hash=capture_hash,
    )
    reused: list[int] = []
    if not force_fresh:
        for replicate in (1, 2, 3):
            record = load_successful_replicate(
                private_repo,
                assessment_id=assessment_id,
                provider=provider,
                candidate_id=candidate_id,
                source_run_key=source_run_key,
                source_run_id=source_run_id,
                capture_hash=capture_hash,
                replicate=replicate,
            )
            if record is None:
                continue
            folder = attempt_root / str(replicate)
            folder.mkdir(parents=True, exist_ok=True)
            status = dict(record["attempt_status"])
            status["reused_from_prior_workflow"] = True
            (folder / "attempt-status.json").write_text(
                json.dumps(status, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            (folder / "review-result.json").write_text(
                json.dumps(record["result"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            reused.append(replicate)

    return {
        "candidate_id": candidate_id,
        "assessment_id": assessment_id,
        "capture_fingerprint": capture_hash,
        "reused_replicates": reused,
        "missing_replicates": [index for index in (1, 2, 3) if index not in reused],
        "force_fresh": force_fresh,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-repo", type=Path, required=True)
    parser.add_argument("--provider", choices=("ChatGPT", "Duck.ai"), required=True)
    parser.add_argument("--candidate-context", type=Path, required=True)
    parser.add_argument("--source-run-key", required=True)
    parser.add_argument("--source-run-id", required=True)
    parser.add_argument("--capture-directory", type=Path, required=True)
    parser.add_argument("--attempt-root", type=Path, required=True)
    parser.add_argument("--force-fresh", action="store_true",
                        help="Do not reuse results when this retry requires fresh screenshots")
    args = parser.parse_args()
    try:
        context = json.loads(args.candidate_context.read_text(encoding="utf-8"))
        if not isinstance(context, dict):
            raise ValueError("Candidate context must be a JSON object")
        summary = restore(
            private_repo=args.private_repo.resolve(),
            provider=args.provider,
            candidate_context=context,
            source_run_key=args.source_run_key,
            source_run_id=args.source_run_id,
            capture_directory=args.capture_directory,
            attempt_root=args.attempt_root,
            force_fresh=args.force_fresh,
        )
        print(json.dumps(summary, indent=2))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Could not restore saved visual-review replicates: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
