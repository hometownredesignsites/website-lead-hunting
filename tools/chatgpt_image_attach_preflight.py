#!/usr/bin/env python3
"""Confirm the four-image anonymous ChatGPT upload path without sending a prompt."""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

from playwright_runner.browser_session import attach_image_files, find_chat_composer


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, action="append", required=True,
                        help="image to upload; provide four distinct images to match guest-mode scoring")
    parser.add_argument("--diagnostic-dir", type=Path, default=Path("artifacts/preflight"))
    args = parser.parse_args()
    images = [path.resolve() for path in args.image]
    if len(images) != 4:
        parser.error("exactly four test images are required")
    for index, image in enumerate(images):
        image.parent.mkdir(parents=True, exist_ok=True)
        if not image.exists():
            Image.new("RGB", (32, 32), (32 + index * 40, 128, 192)).save(image, format="PNG")

    diagnostic_dir = args.diagnostic_dir.resolve()
    diagnostic_dir.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright, tempfile.TemporaryDirectory(prefix="chatgpt-preflight-profile-") as profile:
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=profile,
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto("https://chatgpt.com/", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1000)
            composer = find_chat_composer(page, timeout_ms=15000)
            if not composer:
                diagnostics = {
                    "url": page.url,
                    "title": page.title(),
                    "body_text": page.locator("body").inner_text()[:12000],
                }
                (diagnostic_dir / "page-diagnostics.json").write_text(
                    json.dumps(diagnostics, indent=2), encoding="utf-8"
                )
                page.screenshot(path=str(diagnostic_dir / "page-screenshot.png"), full_page=True)
                raise RuntimeError(
                    "Guest composer unavailable; diagnostic page text and screenshot saved"
                )
            try:
                uploaded = attach_image_files(page, images, timeout_ms=20000)
            except Exception as exc:
                diagnostics = {
                    "url": page.url,
                    "title": page.title(),
                    "body_text": page.locator("body").inner_text()[:12000],
                    "error": f"{type(exc).__name__}: {exc}",
                }
                (diagnostic_dir / "upload-diagnostics.json").write_text(
                    json.dumps(diagnostics, indent=2), encoding="utf-8"
                )
                page.screenshot(path=str(diagnostic_dir / "upload-screenshot.png"), full_page=True)
                raise
            summary = [{key: item.get(key) for key in ("status", "filename", "bytes", "width", "height")}
                       for item in uploaded]
            print(json.dumps({"anonymous_image_upload": "confirmed", "prompt_sent": False,
                              "expected_attachment_count": 4,
                              "attachments": summary}, indent=2))
        finally:
            context.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
