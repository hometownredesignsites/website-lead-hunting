#!/usr/bin/env python3
"""Dispatch at most one legacy ChatGPT recovery site per hour."""
from __future__ import annotations

import argparse
import json
import os
import re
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


def recovery_run_key(candidate: dict, run_id: int | str) -> str:
    host = normalized_host(str(candidate.get("website_url") or ""))
    slug = re.sub(r"[^a-z0-9]+", "-", host).strip("-")[:40] or "site"
    return f"direct-{slug}-{run_id}"


def latest_review_result(queue_path: Path, candidate: dict, run_id: int | str) -> tuple[str, dict] | None:
    """Read a completed review result committed by the visual-review workflow."""
    run_key = recovery_run_key(candidate, run_id)
    repo_root = queue_path.resolve().parents[2]
    batch_path = repo_root / "runs" / run_key / "CHATGPT_VISUAL_REVIEW_BATCH.json"
    if not batch_path.is_file():
        return None
    batch = json.loads(batch_path.read_text(encoding="utf-8-sig"))
    if str(batch.get("source_lead_hunt_run_id") or "") != str(run_id):
        return None

    candidate_id = run_key
    if candidate_id not in batch.get("candidate_ids", []):
        return None
    by_status = batch.get("candidate_ids_by_status") or {}
    passed_ids = set(by_status.get("passed") or [])
    failed_ids = set(by_status.get("failed") or [])
    retry_ids = set(by_status.get("retry-needed") or [])
    if candidate_id in passed_ids:
        outcome = (batch.get("site_outcomes_by_candidate") or {}).get(candidate_id)
        valid_scorecard = int((batch.get("scorecard_validation_statuses") or {}).get("valid", 0)) > 0
        completed_execution = int((batch.get("execution_statuses") or {}).get("completed", 0)) > 0
        if valid_scorecard and completed_execution and outcome in {"pass", "medium", "high"}:
            return "passed", batch
    if candidate_id in failed_ids or candidate_id in retry_ids:
        return "failed", batch
    return None


def reconcile_latest_failed_assessment(queue: dict, queue_path: Path,
                                       repository: str, ref: str, token: str) -> bool:
    """Reconcile the latest site capture and its scorecard before advancing."""
    history = queue.get("dispatch_history") or []
    if not history:
        return False
    try:
        runs = github_json(token,
            f"/repos/{repository}/actions/workflows/{WORKFLOW_FILE}/runs"
            f"?branch={ref}&event=workflow_dispatch&per_page=100")
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"Could not reconcile the most recent recovery assessment: {exc}", file=sys.stderr)
        return False

    candidates_by_id = {entry.get("candidate_id"): entry for entry in queue.get("entries", [])}
    seen_candidates: set[str] = set()
    for latest in reversed(history):
        candidate_id = str(latest.get("candidate_id") or "")
        if not candidate_id or candidate_id in seen_candidates:
            continue
        seen_candidates.add(candidate_id)
        candidate = candidates_by_id.get(candidate_id)
        if not candidate or candidate.get("status") != "dispatched":
            continue
        expected_name = f"Legacy recovery {queue.get('queue_key')} — {candidate.get('business_name')}"
        matching = [run for run in runs.get("workflow_runs", [])
                    if run.get("name") == expected_name
                    and run.get("created_at")
                    and parse_time(run["created_at"]) >= parse_time(str(latest.get("dispatched_at") or ""))]
        if not matching:
            continue
        run = max(matching, key=lambda item: item.get("created_at") or "")
        if run.get("status") != "completed":
            continue
        try:
            jobs = github_json(token,
                f"/repos/{repository}/actions/runs/{run['id']}/jobs?per_page=100")
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError) as exc:
            print(f"Could not inspect recovery run {run.get('id')}: {exc}", file=sys.stderr)
            continue
        capture_job = next((job for job in jobs.get("jobs", []) if job.get("name") == "capture"), None)
        if capture_job is None or capture_job.get("status") != "completed":
            continue
        if source_assessment_complete(queue_path, candidate):
            candidate.update({"status": "completed", "completed_at": now_utc().isoformat(timespec="seconds"),
                              "completion_source": "valid completed assessment in source candidate ledger"})
            print(f"Marked {candidate['business_name']} completed from its source candidate ledger.")
            return True

        failure_kind = None
        review_run_id = None
        batch = None
        if capture_job.get("conclusion") == "failure":
            failure_kind = "capture"
        elif capture_job.get("conclusion") == "success" and run.get("conclusion") == "success":
            review_result = latest_review_result(queue_path, candidate, run["id"])
            if review_result is None:
                continue
            review_status, batch = review_result
            if review_status == "passed":
                candidate.update({
                    "status": "completed",
                    "completed_at": now_utc().isoformat(timespec="seconds"),
                    "completion_source": (
                        "valid completed scorecard in visual review run "
                        f"{batch.get('review_workflow_run_id')}"
                    ),
                })
                print(f"Marked {candidate['business_name']} completed after a valid scorecard.")
                return True
            failure_kind = "visual_review"
            review_run_id = batch.get("review_workflow_run_id")
        else:
            continue

        retries = int(candidate.get("capture_retry_count", 0)) + 1
        candidate["capture_retry_count"] = retries
        if failure_kind == "capture":
            candidate["last_capture_failure_run_id"] = str(run.get("id"))
            candidate["last_capture_failure_url"] = run.get("html_url")
            candidate["last_capture_failure_at"] = run.get("updated_at")
        else:
            candidate["last_assessment_failure_run_id"] = str(review_run_id or "")
            candidate["last_assessment_source_run_id"] = str(run.get("id"))
            candidate["last_assessment_failure_url"] = (
                f"https://github.com/{repository}/actions/runs/{review_run_id}"
                if review_run_id else None
            )
            candidate["last_assessment_failure_at"] = (
                batch.get("updated_at") if batch else None
            ) or run.get("updated_at")
        if retries <= MAX_CAPTURE_RETRIES:
            candidate["status"] = "queued"
            if failure_kind == "capture":
                candidate["retry_reason"] = (
                    f"Capture job {run.get('id')} failed before visual assessment; "
                    f"retry {retries}/{MAX_CAPTURE_RETRIES} after the one-site-per-hour rate gate."
                )
                print(f"Requeued {candidate['business_name']} after its failed capture; hourly rate gate remains in effect.")
            else:
                candidate["retry_reason"] = (
                    f"Visual review run {review_run_id} ended without a valid completed scorecard; "
                    f"retry {retries}/{MAX_CAPTURE_RETRIES} after the one-site-per-hour rate gate."
                )
                print(f"Requeued {candidate['business_name']} after its review failed before scorecard recording.")
        else:
            candidate["status"] = "failed"
            candidate["failed_at"] = now_utc().isoformat(timespec="seconds")
            print(f"Stopped retries for {candidate['business_name']} after {MAX_CAPTURE_RETRIES} recovery retries.")
        return True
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


def process(queue_path: Path, repository: str, ref: str, token: str, *,
            dry_run: bool = False, bypass_rate_limit: bool = False) -> bool:
    queue = json.loads(queue_path.read_text(encoding="utf-8-sig"))
    interval_hours = int(queue.get("rate_limit_hours", 1))
    if interval_hours < 1:
        raise ValueError("rate_limit_hours must be at least 1")
    queue_changed = False
    if not dry_run:
        queue_changed = reconcile_latest_failed_assessment(queue, queue_path, repository, ref, token)
    queue_changed = skip_completed_queued_entries(queue, queue_path) or queue_changed
    if queue_changed and not dry_run:
        queue_path.write_text(json.dumps(queue, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    last_dispatched = parse_time(queue.get("last_dispatched_at"))
    current = now_utc()
    if bypass_rate_limit:
        print("Rate gate bypass enabled for this manual recovery dispatch.")
    elif last_dispatched and current < last_dispatched + timedelta(hours=interval_hours):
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
        "rate_limit_bypassed": bypass_rate_limit,
    })
    queue_path.write_text(json.dumps(queue, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if bypass_rate_limit:
        print(f"Dispatched {candidate['business_name']} with the temporary rate-gate override.")
    else:
        print(f"Dispatched {candidate['business_name']}; next site is eligible in {interval_hours} hour(s).")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queue", type=Path, required=True)
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--ref", default=os.environ.get("GITHUB_REF_NAME", ""))
    parser.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--bypass-rate-limit",
        action="store_true",
        help="Bypass the hourly gate for this manual dispatch while restoring queue cadence.",
    )
    args = parser.parse_args()
    try:
        if not args.repository or not args.ref:
            raise ValueError("repository and ref are required")
        if not args.dry_run and not args.token:
            raise ValueError("GITHUB_TOKEN is required")
        process(
            args.queue,
            args.repository,
            args.ref,
            args.token,
            dry_run=args.dry_run,
            bypass_rate_limit=args.bypass_rate_limit,
        )
    except (OSError, ValueError, KeyError, json.JSONDecodeError, urllib.error.URLError, RuntimeError) as exc:
        print(f"Legacy recovery dispatch failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
