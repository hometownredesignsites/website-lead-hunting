#!/usr/bin/env python3
"""Capture a uniform scrolled desktop viewport for sticky-header assessment."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

try:
    from .lead_hunt import host_of, public_host
except ImportError:
    from lead_hunt import host_of, public_host


WIDTH, HEIGHT = 1240, 690


def candidate_url(candidate: dict) -> str:
    url = str(candidate.get("website") or candidate.get("final_url") or "").strip()
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise ValueError("Candidate website URL is invalid") from exc
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("Candidate website URL must be HTTP or HTTPS")
    if not public_host(parts.hostname):
        raise ValueError("Candidate website host is not publicly routable")
    return url


async def capture(browser, folder: Path) -> dict:
    candidate = json.loads((folder / "candidate.json").read_text(encoding="utf-8"))
    url = candidate_url(candidate)
    page = await browser.new_page(viewport={"width": WIDTH, "height": HEIGHT}, device_scale_factor=1)
    public_cache: dict[str, bool] = {}

    async def guard(route):
        try:
            parts = urlsplit(route.request.url)
        except ValueError:
            await route.abort()
            return
        host = (parts.hostname or "").lower().rstrip(".")
        if parts.scheme in {"http", "https"}:
            if host not in public_cache:
                public_cache[host] = public_host(host)
            if not public_cache[host]:
                await route.abort()
                return
        await route.continue_()

    await page.route("**/*", guard)
    try:
        response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        if response is None:
            raise RuntimeError("Website navigation returned no main-document response")
        if not public_host(host_of(page.url)):
            raise ValueError("Website redirected to a non-public host")
        try:
            await page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        try:
            await page.evaluate("() => document.fonts.ready.then(() => true)")
        except Exception:
            pass
        await page.evaluate("() => window.scrollTo({top: 3.15 * window.innerHeight, behavior: 'instant'})")
        await page.wait_for_timeout(700)
        position = await page.evaluate("""() => {
            const root = document.scrollingElement || document.documentElement;
            const navElements = [...document.querySelectorAll('header, nav, [role=navigation]')]
                .filter(el => {
                    const s = getComputedStyle(el);
                    const r = el.getBoundingClientRect();
                    return (s.position === 'fixed' || s.position === 'sticky') && r.height > 0;
                });
            const nav = navElements.map(el => {
                    const r = el.getBoundingClientRect();
                    return {tag: el.tagName.toLowerCase(), id: el.id || '',
                        top: Math.round(r.top), bottom: Math.round(r.bottom), height: Math.round(r.height)};
                });
            const occluders = navElements.map((el, index) => ({el, ...nav[index]}))
                .filter(item => item.top <= 0 && item.bottom > 0);
            const overlapItems = [];
            for (const item of occluders) {
                const startY = Math.max(8, item.top + 20), endY = Math.min(innerHeight - 8, item.bottom);
                for (let y = startY; y < endY && overlapItems.length < 30; y += 18) {
                    for (const x of [innerWidth * .25, innerWidth * .5, innerWidth * .75]) {
                        const stack = document.elementsFromPoint(Math.round(x), Math.round(y));
                        const headerIndex = stack.findIndex(el => item.el === el || item.el.contains(el));
                        if (headerIndex < 0) continue;
                        const content = stack.slice(headerIndex + 1).find(el => {
                            if (item.el.contains(el) || ['HTML', 'BODY'].includes(el.tagName)) return false;
                            const s = getComputedStyle(el), r = el.getBoundingClientRect();
                            if (s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity || 1) <= .05 ||
                                r.width < 2 || r.height < 2) return false;
                            const text = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
                            const media = ['IMG', 'VIDEO', 'SVG', 'CANVAS'].includes(el.tagName);
                            return media || (text.length >= 3 && text.length <= 240);
                        });
                        if (content) {
                            const text = (content.innerText || content.getAttribute('alt') || content.textContent || '')
                                .trim().replace(/\\s+/g, ' ');
                            overlapItems.push({tag: content.tagName.toLowerCase(), text: text.slice(0, 100),
                                point: {x: Math.round(x), y}});
                        }
                    }
                }
            }
            return {scrollTop: Math.round(window.scrollY || root.scrollTop),
                scrollHeight: root.scrollHeight, viewportHeight: root.clientHeight, stickyElements: nav,
                stickyContentOverlaps: overlapItems.slice(0, 30)};
        }""")
        path = folder / "desktop_scroll.jpg"
        await page.screenshot(path=str(path), type="jpeg", quality=92, full_page=False,
                              animations="disabled", timeout=45000)
        with Image.open(path) as image:
            if image.size != (WIDTH, HEIGHT):
                raise RuntimeError(f"Unexpected scrolled screenshot dimensions: {image.size}")
            image.verify()
        manifest_path = folder / "input-manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {"images": []}
        images = manifest.setdefault("images", [])
        images[:] = [item for item in images if item.get("view") != "desktop_scroll"]
        images.append({"view": "desktop_scroll", "viewport": "desktop_scroll",
                       "source_dimensions": {"width": WIDTH, "height": HEIGHT},
                       "source_top_px": position["scrollTop"],
                       "scrollable_height_px": max(0, position["scrollHeight"] - position["viewportHeight"]),
                       "crop": "fresh 1240x690 desktop viewport after a two-screen scroll",
                       "path": path.name, "http_status": response.status,
                       "sticky_elements": position["stickyElements"]})
        manifest["desktop_scroll_capture"] = {"method": "window scroll by 3.15 viewport heights",
                                               "scroll_position_px": position["scrollTop"],
                                               "sticky_elements": position["stickyElements"],
                                               "sticky_content_overlaps": position["stickyContentOverlaps"],
                                               "sticky_content_overlap_count": len(position["stickyContentOverlaps"])}
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"candidate_id": folder.name, "status": "captured", "http_status": response.status,
                "final_url": page.url, "screenshot": path.name, "scroll_position_px": position["scrollTop"],
                "sticky_elements": position["stickyElements"]}
    finally:
        await page.close()


async def main_async(input_dir: Path) -> list[dict]:
    from playwright.async_api import async_playwright

    executable_path = os.environ.get("WEBSITE_CAPTURE_CHROMIUM_EXECUTABLE") or None
    headless = os.environ.get("WEBSITE_CAPTURE_HEADLESS", "false").strip().lower() == "true"
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=headless, executable_path=executable_path)
        try:
            results = []
            for folder in sorted(path for path in input_dir.iterdir()
                                 if path.is_dir() and (path / "candidate.json").is_file()):
                result = await capture(browser, folder)
                results.append(result)
                print(json.dumps(result, ensure_ascii=False), flush=True)
            return results
        finally:
            await browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    args = parser.parse_args()
    results = asyncio.run(main_async(args.input_dir.resolve()))
    print(json.dumps({"captured": len(results)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
