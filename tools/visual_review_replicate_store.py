"""Durable storage for validated visual-review replicate results."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from urllib.parse import urlparse
from typing import Any


CAPTURE_FILES = (
    "desktop_top.jpg",
    "desktop_mid.jpg",
    "mobile_top.jpg",
    "mobile_mid.jpg",
)


def website_key(website_url: str) -> str:
    parsed = urlparse(website_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host:
        raise ValueError(f"Candidate has no valid website host: {website_url!r}")
    return host


def capture_fingerprint(capture_directory: Path) -> str:
    digest = hashlib.sha256()
    optional = ("desktop_bottom.jpg", "mobile_bottom.jpg")
    filenames = (*CAPTURE_FILES, *(name for name in optional if (capture_directory / name).is_file()))
    for filename in filenames:
        path = capture_directory / filename
        if not path.is_file():
            raise ValueError(f"Required visual-review capture is missing: {path}")
        digest.update(filename.encode("utf-8"))
        digest.update(b"\0")
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        digest.update(b"\0")
    return digest.hexdigest()


def assessment_key(*, provider: str, context: dict[str, Any], source_run_key: str,
                   source_run_id: str, capture_hash: str) -> str:
    identity = {
        "provider": provider,
        "candidate_id": str(context["candidate_id"]),
        "website_key": website_key(str(context["website_url"])),
        "source_run_key": str(source_run_key),
        "source_run_id": str(source_run_id),
        "capture_fingerprint": capture_hash,
    }
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def replicate_result_path(private_repo: Path, assessment_id: str, replicate: int) -> Path:
    if replicate not in (1, 2, 3):
        raise ValueError(f"Replicate must be 1, 2, or 3, got {replicate}")
    return private_repo / "scores" / "visual_review_replicates" / assessment_id / f"replicate-{replicate}.json"


def is_valid_success(result: Any, status: Any, candidate_id: str) -> bool:
    if not isinstance(status, dict) or status.get("status") != "passed":
        return False
    if not isinstance(result, dict) or result.get("status") != "passed":
        return False
    review = result.get("review")
    return (
        isinstance(review, dict)
        and review.get("candidate_id") == candidate_id
        and review.get("scorecard_validation_status") == "valid"
        and isinstance(review.get("visual_opportunity_score"), int)
        and not isinstance(review.get("visual_opportunity_score"), bool)
        and 0 <= review["visual_opportunity_score"] <= 100
        and review.get("site_outcome") in {"pass", "medium", "high"}
    )


def save_successful_replicate(private_repo: Path, *, assessment_id: str, provider: str,
                              candidate_id: str, source_run_key: str, source_run_id: str,
                              capture_hash: str, replicate: int, result: dict[str, Any],
                              attempt_status: dict[str, Any]) -> Path:
    path = replicate_result_path(private_repo, assessment_id, replicate)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "schema_version": 1,
        "assessment_id": assessment_id,
        "provider": provider,
        "candidate_id": candidate_id,
        "source_run_key": str(source_run_key),
        "source_run_id": str(source_run_id),
        "capture_fingerprint": capture_hash,
        "replicate": replicate,
        "attempt_status": attempt_status,
        "result": result,
    }
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def load_successful_replicate(private_repo: Path, *, assessment_id: str, provider: str,
                              candidate_id: str, source_run_key: str, source_run_id: str,
                              capture_hash: str, replicate: int) -> dict[str, Any] | None:
    path = replicate_result_path(private_repo, assessment_id, replicate)
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    expected = {
        "schema_version": 1,
        "assessment_id": assessment_id,
        "provider": provider,
        "candidate_id": candidate_id,
        "source_run_key": str(source_run_key),
        "source_run_id": str(source_run_id),
        "capture_fingerprint": capture_hash,
        "replicate": replicate,
    }
    if not isinstance(record, dict) or any(record.get(key) != value for key, value in expected.items()):
        return None
    if not is_valid_success(record.get("result"), record.get("attempt_status"), candidate_id):
        return None
    return record
