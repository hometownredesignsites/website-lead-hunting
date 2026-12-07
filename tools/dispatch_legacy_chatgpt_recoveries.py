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

API_ROOT = "https://api.github.com"
WORKFLOW_FILE = "direct-url-visual-assessment.yml"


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


def process(queue_path: Path, repository: str, ref: str, token: str, *, dry_run: bool = False) -> bool:
    queue = json.loads(queue_path.read_text(encoding="utf-8-sig"))
    interval_hours = int(queue.get("rate_limit_hours", 1))
    if interval_hours < 1:
        raise ValueError("rate_limit_hours must be at least 1")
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
