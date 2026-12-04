#!/usr/bin/env python3
"""Confirm anonymous ChatGPT image upload without sending a prompt."""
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
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--diagnostic-dir", type=Path, default=Path("artifacts/preflight"))
    args = parser.parse_args()
    image = args.image.resolve()
    image.parent.mkdir(parents=True, exist_ok=True)
    if not image.exists():
        Image.new("RGB", (32, 32), (32, 128, 192)).save(image, format="PNG")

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
            uploaded = attach_image_files(page, [image], timeout_ms=20000)
            summary = [{key: item.get(key) for key in ("status", "filename", "bytes", "width", "height")}
                       for item in uploaded]
            print(json.dumps({"anonymous_image_upload": "confirmed", "prompt_sent": False,
                              "attachments": summary}, indent=2))
        finally:
            context.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
