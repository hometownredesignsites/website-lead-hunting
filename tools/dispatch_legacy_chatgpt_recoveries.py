#!/usr/bin/env python3
"""Dispatch at most one legacy ChatGPT recovery site per hour."""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

API_ROOT = "https://api.github.com"
WORKFLOW_FILE = "direct-url-visual-assessment.yml"
MAX_CAPTURE_RETRIES = 2


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def dispatch(token: str, repository: str, ref: str, queue_key: str, candidate: dict) -> None:
    payload = {
        "ref": ref,
        "inputs": {
            "business_name": candidate["business_name"],
            "website_url": candidate["website_url"],
            "category": candidate.get("category", ""),
            "city": candidate.get("city", ""),
            "recovery_queue_key": queue_key,
        },
    }
    request = urllib.request.Request(
        f"{API_ROOT}/repos/{repository}/actions/workflows/{WORKFLOW_FILE}/dispatches",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "website-lead-hunting-legacy-recovery-dispatcher",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        if response.status != 204:
            raise RuntimeError(f"GitHub workflow dispatch returned HTTP {response.status}")


def github_json(token: str, endpoint: str) -> dict:
    request = urllib.request.Request(
        f"{API_ROOT}{endpoint}",
        headers={"Accept": "application/vnd.github+json",
                 "Authorization": f"Bearer {token}",
                 "X-GitHub-Api-Version": "2022-11-28",
                 "User-Agent": "website-lead-hunting-legacy-recovery-dispatcher"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def normalized_host(value: str) -> str:
    return (urlsplit(value.strip()).hostname or "").casefold().removeprefix("www.")


def source_assessment_complete(queue_path: Path, candidate: dict) -> bool:
    """Check the source candidate record before retrying or selecting a queued site."""
    source_run_key = str(candidate.get("source_run_key") or "")
    if not source_run_key:
        return False
    repo_root = queue_path.resolve().parents[2]
    ledger_path = repo_root / "runs" / source_run_key / "CANDIDATE_LEDGER.jsonl"
    if not ledger_path.is_file():
        return False
    target_host = normalized_host(str(candidate.get("website_url") or ""))
    if not target_host:
        return False
    for line in ledger_path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        row_host = normalized_host(str(row.get("canonical_url") or row.get("final_url") or ""))
        if row_host != target_host:
            continue
        review = row.get("chatgpt_visual_review") or {}
        if (review.get("status") == "passed"
                and review.get("scorecard_validation_status") == "valid"
                and review.get("site_outcome") in {"pass", "medium", "high"}
                and review.get("replicates_completed", 3) == 3):
            return True
    return False


def reconcile_latest_failed_capture(queue: dict, queue_path: Path,
                                    repository: str, ref: str, token: str) -> bool:
    """Requeue the latest dispatched site only when its capture job failed."""
    history = queue.get("dispatch_history") or []
    if not history:
        return False
    latest = history[-1]
    candidate_id = latest.get("candidate_id")
    candidate = next((entry for entry in queue.get("entries", [])
                      if entry.get("candidate_id") == candidate_id), None)
    if not candidate or candidate.get("status") != "dispatched":
        return False
    expected_name = f"Legacy recovery {queue.get('queue_key')} — {candidate.get('business_name')}"
    try:
        runs = github_json(token,
            f"/repos/{repository}/actions/workflows/{WORKFLOW_FILE}/runs"
            f"?branch={ref}&event=workflow_dispatch&per_page=100")
        matching = [run for run in runs.get("workflow_runs", [])
                    if run.get("name") == expected_name
                    and run.get("created_at")
                    and parse_time(run["created_at"]) >= parse_time(str(latest.get("dispatched_at") or ""))]
        if not matching:
            return False
        run = max(matching, key=lambda item: item.get("created_at") or "")
        if run.get("status") != "completed" or run.get("conclusion") != "failure":
            return False
        jobs = github_json(token,
            f"/repos/{repository}/actions/runs/{run['id']}/jobs?per_page=100")
        capture_failed = any(job.get("name") == "capture"
                             and job.get("conclusion") == "failure"
                             for job in jobs.get("jobs", []))
        if not capture_failed:
            return False
        if source_assessment_complete(queue_path, candidate):
            candidate.update({"status": "completed", "completed_at": now_utc().isoformat(timespec="seconds"),
                              "completion_source": "valid completed assessment in source candidate ledger"})
            print(f"Skipped retry for {candidate['business_name']}; its source ledger already has a completed assessment.")
            return True
        retries = int(candidate.get("capture_retry_count", 0)) + 1
        candidate["capture_retry_count"] = retries
        candidate["last_capture_failure_run_id"] = str(run.get("id"))
        candidate["last_capture_failure_url"] = run.get("html_url")
        candidate["last_capture_failure_at"] = run.get("updated_at")
        if retries <= MAX_CAPTURE_RETRIES:
            candidate["status"] = "queued"
            candidate["retry_reason"] = (
                f"Capture job {run.get('id')} failed before visual assessment; "
                f"retry {retries}/{MAX_CAPTURE_RETRIES} after the one-site-per-hour rate gate."
            )
            print(f"Requeued {candidate['business_name']} after its failed capture; hourly rate gate remains in effect.")
        else:
            candidate["status"] = "failed"
            candidate["failed_at"] = now_utc().isoformat(timespec="seconds")
            print(f"Stopped retries for {candidate['business_name']} after {MAX_CAPTURE_RETRIES} capture retries.")
        return True
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"Could not reconcile the most recent recovery capture: {exc}", file=sys.stderr)
        return False


def skip_completed_queued_entries(queue: dict, queue_path: Path) -> bool:
    """Mark already completed source assessments so they do not consume a dispatch."""
    changed = False
    for candidate in queue.get("entries", []):
        if candidate.get("status") != "queued":
            continue
        try:
            if source_assessment_complete(queue_path, candidate):
                candidate.update({"status": "completed", "completed_at": now_utc().isoformat(timespec="seconds"),
                                  "completion_source": "valid completed assessment in source candidate ledger"})
                print(f"Skipping {candidate['business_name']}; its source ledger already has a completed assessment.")
                changed = True
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"Could not verify source assessment for {candidate.get('business_name')}: {exc}", file=sys.stderr)
    return changed


def process(queue_path: Path, repository: str, ref: str, token: str, *, dry_run: bool = False) -> bool:
    queue = json.loads(queue_path.read_text(encoding="utf-8-sig"))
    interval_hours = int(queue.get("rate_limit_hours", 1))
    if interval_hours < 1:
        raise ValueError("rate_limit_hours must be at least 1")
    queue_changed = False
    if not dry_run:
        queue_changed = reconcile_latest_failed_capture(queue, queue_path, repository, ref, token)
    queue_changed = skip_completed_queued_entries(queue, queue_path) or queue_changed
    if queue_changed and not dry_run:
        queue_path.write_text(json.dumps(queue, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    last_dispatched = parse_time(queue.get("last_dispatched_at"))
    current = now_utc()
    if last_dispatched and current < last_dispatched + timedelta(hours=interval_hours):
        due = last_dispatched + timedelta(hours=interval_hours)
        print(f"Rate gate closed until {due.isoformat(timespec='minutes')}.")
        return False

    candidate = next((entry for entry in queue.get("entries", [])
                      if entry.get("status") == "queued"), None)
    if candidate is None:
        print("No queued legacy recovery sites remain.")
        return False

    if dry_run:
        print(f"Would dispatch {candidate['business_name']} ({candidate['website_url']}).")
        return True

    dispatch(token, repository, ref, queue["queue_key"], candidate)
    dispatched_at = current.isoformat(timespec="seconds")
    candidate["status"] = "dispatched"
    candidate["dispatched_at"] = dispatched_at
    candidate["dispatch_workflow"] = WORKFLOW_FILE
    candidate["dispatch_attempt"] = int(candidate.get("capture_retry_count", 0)) + 1
    queue["last_dispatched_at"] = dispatched_at
    queue.setdefault("dispatch_history", []).append({
        "candidate_id": candidate["candidate_id"],
        "business_name": candidate["business_name"],
        "dispatched_at": dispatched_at,
    })
    queue_path.write_text(json.dumps(queue, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Dispatched {candidate['business_name']}; next site is eligible in {interval_hours} hour(s).")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", type=Path, required=True)
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--ref", default=os.environ.get("GITHUB_REF_NAME", ""))
    parser.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        if not args.repository or not args.ref:
            raise ValueError("repository and ref are required")
        if not args.dry_run and not args.token:
            raise ValueError("GITHUB_TOKEN is required")
        process(args.queue, args.repository, args.ref, args.token, dry_run=args.dry_run)
    except (OSError, ValueError, KeyError, json.JSONDecodeError, urllib.error.URLError, RuntimeError) as exc:
        print(f"Legacy recovery dispatch failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
