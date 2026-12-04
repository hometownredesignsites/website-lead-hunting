#!/usr/bin/env python3
"""Run three isolated ChatGPT replicates for one screenshot/prompt condition."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from playwright_runner.browser_session import find_chat_composer
from playwright_runner.recovery import click_new_chat_button_if_visible
from playwright_runner.stage_runner import run_stage_once
from visual_replicate_aggregation import choose_aggregate_score


STANDARD_FILES = ("desktop_top.jpg", "desktop_mid.jpg", "mobile_top.jpg", "mobile_mid.jpg")
LOWER_FILES = ("desktop_lower.jpg", "mobile_lower.jpg")
CONDITIONS = {f"{prompt}_{count}": (prompt, int(count))
              for prompt in ("baseline", "rubric", "fewshot") for count in (4, 6)}

REDESIGN_GUIDANCE = """\
Additional redesign-cue calibration: For design freshness, readability, and layout/mobile use, score concrete visible cues and their effect. Repeated dated graphics, small or hard-to-scan controls, dense text, narrow fixed-width content with excessive empty margins, clipped/overflowing content, and weak hierarchy are evidence when visible in the supplied screenshot. Cite the screenshot and explain the user impact. Strong branding or attractive images do not cancel a separate readability or layout problem. Do not infer datedness from palette, copyright year, or personal style preference. Reserve severe for pervasive issues that materially impair readability, navigation, trust, or task completion; use moderate for repeated material problems with a clear but limited impact."""

FEW_SHOT_EXAMPLES = """\
Calibration examples (general demonstrations, not observations about the target site):
- High example: Several page areas show a visibly dated visual system, dense copy, very small controls, and broad unused margins around a constrained layout. Cite the separate cues, score the affected factors at moderate or severe according to their impact, and recognize that a strong logo or good photos do not erase those problems.
- Medium example: The site remains readable and usable on desktop and mobile, but a repeated localized weakness such as dense copy or undersized controls makes scanning harder. Score only the affected factors as moderate; do not turn ordinary polish requests into redesign evidence.
- Pass example: The site uses a consistent contemporary layout, readable text and contrast, usable mobile controls, and effective imagery. Minor refinements alone do not establish material redesign need.
Apply these examples as evidence-to-severity demonstrations. Do not copy their conclusions unless the target screenshots show the same cues."""


def guest_block_reason(page, error: Exception | None = None) -> str | None:
    message = str(error or "").casefold()
    if "sign in to continue" in message or "sign-in gate" in message:
        return "ChatGPT requires sign-in; guest review cannot proceed."
    if "guest composer unavailable" in message or "could not find composer" in message:
        return "Logged-out ChatGPT composer is unavailable; guest review cannot proceed."
    try:
        if page.get_by_text("Sign in to continue", exact=True).first.is_visible():
            return "ChatGPT requires sign-in; guest review cannot proceed."
    except Exception:
        pass
    return None


def is_transient_failure(error: Exception) -> bool:
    message = str(error).casefold()
    transient_markers = (
        "timeout", "timed out", "did not confirm uploaded image",
        "execution context was destroyed", "target page, context or browser has been closed",
        "net::", "temporarily unavailable", "connection reset", "connection closed",
        "could not find a visible chat attachment control",
    )
    return any(marker in message for marker in transient_markers)


def selected_files(site_dir: Path, image_count: int) -> tuple[list[Path], list[dict]]:
    names = (STANDARD_FILES if image_count == 4 else
             ("desktop_top.jpg", "desktop_mid_lower.jpg", "mobile_top.jpg", "mobile_mid_lower.jpg"))
    files = [site_dir / name for name in names]
    if any(not path.is_file() for path in files):
        raise FileNotFoundError("One or more expected experiment screenshots are missing")
    context = json.loads((site_dir / "candidate-context.json").read_text(encoding="utf-8"))
    if image_count == 6:
        source_screenshots = context.get("screenshots", [])
        by_name = {item.get("filename"): item for item in source_screenshots}
        desktop_panel = dict(by_name.get("desktop_mid.jpg") or {})
        mobile_panel = dict(by_name.get("mobile_mid.jpg") or {})
        desktop_panel.update({"filename": "desktop_mid_lower.jpg", "view": "mid_and_lower",
                              "panel_views": ["mid", "lower"]})
        mobile_panel.update({"filename": "mobile_mid_lower.jpg", "view": "mid_and_lower",
                             "panel_views": ["mid", "lower"]})
        context["screenshots"] = [
            by_name.get("desktop_top.jpg"),
            desktop_panel if desktop_panel.get("viewport") == "desktop" else None,
            by_name.get("mobile_top.jpg"),
            mobile_panel if mobile_panel.get("viewport") == "mobile" else None,
        ]
        context["visual_view_count"] = 6
    else:
        context["screenshots"] = [item for item in context.get("screenshots", [])
                                  if item.get("filename") in names]
        context["visual_view_count"] = 4
    if any(item is None for item in context["screenshots"]) or {item.get("filename") for item in context["screenshots"]} != set(names):
        raise ValueError("Candidate context does not match the selected screenshot condition")
    return files, context


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures-dir", type=Path, required=True)
    parser.add_argument("--site-id", required=True)
    parser.add_argument("--condition", choices=sorted(CONDITIONS), required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    site_dir = args.captures_dir.resolve() / "sites" / args.site_id
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=False)
    prompt_variant, image_count = CONDITIONS[args.condition]
    images, context = selected_files(site_dir, image_count)
    context_path = output_dir / "candidate-context.json"
    context_path.write_text(json.dumps(context, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    instructions = (site_dir / f"instructions_{image_count}.txt").read_text(encoding="utf-8")
    prompt = (site_dir / f"prompt_{image_count}.txt").read_text(encoding="utf-8")
    if prompt_variant in {"rubric", "fewshot"}:
        instructions += "\n\n" + REDESIGN_GUIDANCE
    if prompt_variant == "fewshot":
        instructions += "\n\n" + FEW_SHOT_EXAMPLES
    combined = "\n\n".join((instructions, "Structured context:\n" + context_path.read_text(encoding="utf-8").strip(), prompt))

    repo_root = Path(__file__).resolve().parents[1]
    validator = repo_root / "tools" / "validate_chatgpt_visual_review.py"
    replicates = []
    with sync_playwright() as playwright:
        with tempfile.TemporaryDirectory(prefix=f"chatgpt-experiment-{args.site_id}-{args.condition}-") as profile:
            context_browser = playwright.chromium.launch_persistent_context(
                user_data_dir=profile,
                headless=False,
                args=["--disable-blink-features=AutomationControlled"],
            )
            try:
                page = context_browser.pages[0] if context_browser.pages else context_browser.new_page()
                page.goto("https://chatgpt.com/", wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(1000)
                guest_composer_available = find_chat_composer(page, timeout_ms=15000) is not None
                blocked_reason = guest_block_reason(page)
                if not guest_composer_available and blocked_reason is None:
                    blocked_reason = "Logged-out ChatGPT composer is unavailable; guest review cannot proceed."
                for replicate in (1, 2, 3):
                    attempt_dir = output_dir / f"replicate-{replicate}"
                    attempt_dir.mkdir()
                    result = {"replicate": replicate, "status": "failed", "score": None,
                              "verdict": "uncertain", "failure": None, "attempt_count": 0}
                    started = time.time()
                    if blocked_reason:
                        if replicate == 1:
                            diagnostics = {
                                "url": page.url,
                                "title": page.title(),
                                "body_text": page.locator("body").inner_text()[:10000],
                                "blocked_reason": blocked_reason,
                            }
                            (attempt_dir / "guest-page-diagnostics.json").write_text(
                                json.dumps(diagnostics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                            page.screenshot(path=str(attempt_dir / "guest-page-screenshot.png"), full_page=True)
                        result.update({"status": "blocked" if replicate == 1 else "skipped_blocked",
                                       "failure": blocked_reason if replicate == 1 else
                                       "Skipped because this guest session is blocked."})
                    else:
                        if replicate > 1:
                            if not click_new_chat_button_if_visible(page):
                                page.goto("https://chatgpt.com/", wait_until="domcontentloaded", timeout=60000)
                            page.wait_for_timeout(1500)
                            if not find_chat_composer(page, timeout_ms=15000):
                                blocked_reason = guest_block_reason(page) or (
                                    "Logged-out ChatGPT composer became unavailable; guest review cannot proceed."
                                )
                                result.update({"status": "blocked", "failure": blocked_reason})

                        for attempt in range(1, 3):
                            if result["status"] == "blocked":
                                break
                            result["attempt_count"] = attempt
                            try:
                                response, metadata = run_stage_once(
                                    page=page,
                                    timeout_ms=120000,
                                    prompt_text=combined,
                                    wait_seconds=70,
                                    post_response_wait_seconds=2,
                                    response_settle_seconds=2,
                                    max_settle_wait_seconds=30,
                                    allow_retry=True,
                                    refresh_before_retry=True,
                                    stage_name=f"visual_experiment_{args.site_id}_{args.condition}_rep{replicate}_attempt{attempt}",
                                    error_screenshot=attempt_dir / "chatgpt-error.png",
                                    image_files=images,
                                    expect_review_score=True,
                                )
                                (attempt_dir / "response.md").write_text(response + "\n", encoding="utf-8")
                                (attempt_dir / "metadata.json").write_text(
                                    json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                                validation = subprocess.run([
                                    sys.executable, str(validator),
                                    "--response", str(attempt_dir / "response.md"),
                                    "--metadata", str(attempt_dir / "metadata.json"),
                                    "--context", str(context_path),
                                    "--output", str(attempt_dir / "review-result.json"),
                                ], cwd=repo_root, text=True, capture_output=True, timeout=300)
                                (attempt_dir / "validation.log").write_text(
                                    validation.stdout + validation.stderr, encoding="utf-8")
                                parsed = json.loads((attempt_dir / "review-result.json").read_text(encoding="utf-8"))
                                review = parsed.get("review") or {}
                                if validation.returncode == 0 and parsed.get("status") == "passed":
                                    result.update({"status": "passed", "score": review.get("visual_opportunity_score"),
                                                   "verdict": review.get("visual_verdict"),
                                                   "scorecard_validation_status": "valid",
                                                   "confirmed_upload_count": len(parsed.get("confirmed_uploaded_images", []))})
                                    break
                                failure = "; ".join(parsed.get("errors", []))[:1000]
                                result.update({"failure": failure,
                                               "scorecard_validation_status": parsed.get("scorecard_validation_status")})
                                break
                            except Exception as exc:
                                result["failure"] = f"{type(exc).__name__}: {exc}"[:1000]
                                blocked_reason = guest_block_reason(page, exc)
                                if blocked_reason:
                                    result.update({"status": "blocked", "failure": blocked_reason})
                                    break
                                if attempt == 1 and is_transient_failure(exc):
                                    result.setdefault("retry_failures", []).append(result["failure"])
                                    page.wait_for_timeout(4000)
                                    if not click_new_chat_button_if_visible(page):
                                        page.goto("https://chatgpt.com/", wait_until="domcontentloaded", timeout=60000)
                                        page.wait_for_timeout(4000)
                                    if not find_chat_composer(page, timeout_ms=15000):
                                        blocked_reason = guest_block_reason(page) or (
                                            "Logged-out ChatGPT composer is unavailable after transient retry."
                                        )
                                        result.update({"status": "blocked", "failure": blocked_reason})
                                        break
                                    continue
                                break
                        if result["status"] == "blocked":
                            blocked_reason = str(result["failure"])
                    result["elapsed_seconds"] = round(time.time() - started, 1)
                    if result.get("status") in {"blocked", "skipped_blocked"}:
                        result["attempt_count"] = 0
                    if result["status"] != "passed":
                        (attempt_dir / "failure.json").write_text(
                            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    replicates.append(result)
                    (attempt_dir / "replicate-status.json").write_text(
                        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            finally:
                context_browser.close()

    valid_reviews = []
    for replicate in replicates:
        review_path = output_dir / f"replicate-{replicate['replicate']}" / "review-result.json"
        if replicate["status"] == "passed" and review_path.is_file():
            review = json.loads(review_path.read_text(encoding="utf-8")).get("review") or {}
            if isinstance(review.get("visual_opportunity_score"), int):
                valid_reviews.append(review)
    aggregate = choose_aggregate_score(valid_reviews) if len(valid_reviews) == 3 else None
    summary = {
        "site_id": args.site_id,
        "condition": args.condition,
        "prompt_variant": prompt_variant,
        "screenshot_count": image_count,
        "replicates_expected": 3,
        "replicates_valid": len(valid_reviews),
        "replicates": replicates,
        "aggregate": aggregate,
        "status": "complete" if len(valid_reviews) == 3 else "incomplete",
        "human_label_included": False,
    }
    (output_dir / "condition-result.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"site_id": args.site_id, "condition": args.condition,
                      "valid_replicates": len(valid_reviews), "aggregate": aggregate,
                      "status": summary["status"]}, indent=2))
    return 0 if summary["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
