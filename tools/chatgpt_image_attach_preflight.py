#!/usr/bin/env python3
"""Confirm anonymous ChatGPT image upload without sending a prompt."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

from playwright_runner.browser_session import attach_image_files, find_chat_composer


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, required=True)
    args = parser.parse_args()
    image = args.image.resolve()
    image.parent.mkdir(parents=True, exist_ok=True)
    if not image.exists():
        Image.new("RGB", (32, 32), (32, 128, 192)).save(image, format="PNG")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False,
            args=["--disable-blink-features=AutomationControlled"])
        try:
            context = browser.new_context()
            page = context.new_page()
            page.goto("https://chatgpt.com/", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(1000)
            if not find_chat_composer(page, timeout_ms=15000):
                raise RuntimeError("Logged-out ChatGPT guest composer unavailable")
            uploaded = attach_image_files(page, [image], timeout_ms=20000)
            summary = [{key: item.get(key) for key in ("status", "filename", "bytes", "width", "height")}
                       for item in uploaded]
            print(json.dumps({"anonymous_image_upload": "confirmed", "prompt_sent": False,
                              "attachments": summary}, indent=2))
            context.close()
        finally:
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
