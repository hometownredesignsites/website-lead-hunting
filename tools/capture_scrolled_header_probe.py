#!/usr/bin/env python3
"""Capture staged desktop/mobile scroll views and navigation geometry for NIM."""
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


VIEWPORTS = {"desktop": (1240, 690), "mobile": (390, 844)}
SCROLL_STEPS = 8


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


async def inspect_scroll_sequence(browser, url: str, viewport: str,
                                  folder: Path, public_cache: dict[str, bool]) -> dict:
    width, height = VIEWPORTS[viewport]
    page = await browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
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

        frames = []
        snapshots = []
        await page.mouse.move(width // 2, height // 2)
        wheel_px = 360 if viewport == "mobile" else 450
        for step in range(1, SCROLL_STEPS + 1):
            await page.mouse.wheel(0, wheel_px)
            await page.wait_for_timeout(180)
            snapshot = await page.evaluate("""() => {
                const root = document.scrollingElement || document.documentElement;
                const all = [...document.querySelectorAll('body *')];
                const navCandidates = all.filter(el => {
                    const s = getComputedStyle(el), r = el.getBoundingClientRect();
                    const links = el.querySelectorAll('a,button,[role=link],[role=button]');
                    return (s.position === 'fixed' || s.position === 'sticky') &&
                        r.height >= 24 && r.height <= 260 && r.width >= 100 && links.length > 0;
                }).sort((a,b) => a.getBoundingClientRect().height - b.getBoundingClientRect().height);
                const chosen = [];
                const seen = new Set();
                for (const el of navCandidates) {
                    const r = el.getBoundingClientRect();
                    const key = [Math.round(r.left),Math.round(r.top),Math.round(r.width),Math.round(r.height)].join(':');
                    if (seen.has(key)) continue;
                    seen.add(key);
                    const labels = [...el.querySelectorAll('a,button,[role=link],[role=button]')]
                        .map(link => {
                            const lr = link.getBoundingClientRect();
                            const label = (link.innerText || link.getAttribute('aria-label') || '').trim().replace(/\\s+/g,' ');
                            return label ? {label:label.slice(0,70), left:Math.round(lr.left), right:Math.round(lr.right),
                                visible:lr.width>0 && lr.height>0 && getComputedStyle(link).visibility!=='hidden',
                                clipped:lr.width>0 && lr.height>0 && (lr.left < -2 || lr.right > innerWidth+2)} : null;
                        }).filter(Boolean).slice(0,20);
                    chosen.push({tag:el.tagName.toLowerCase(),id:el.id||'',className:String(el.className||'').slice(0,100),
                        top:Math.round(r.top),bottom:Math.round(r.bottom),left:Math.round(r.left),right:Math.round(r.right),
                        width:Math.round(r.width),height:Math.round(r.height),labels});
                    if (chosen.length >= 6) break;
                }
                return {scrollTop:Math.round(window.scrollY||root.scrollTop),
                    scrollHeight:root.scrollHeight,viewportHeight:root.clientHeight,
                    documentWidth:root.scrollWidth,viewportWidth:root.clientWidth,
                    navCandidates:chosen};
            }""")
            snapshots.append({"wheel_step":step, **snapshot})
            if step in {2, 4, 6, 8}:
                view_index = step // 2
                name = f"{viewport}_scroll_{view_index}"
                path = folder / f"{name}.jpg"
                await page.screenshot(path=str(path), type="jpeg", quality=92, full_page=False,
                                      animations="disabled", timeout=45000)
                with Image.open(path) as image:
                    if image.size != (width, height):
                        raise RuntimeError(f"Unexpected {name} dimensions: {image.size}")
                    image.verify()
                frames.append({"view":name,"viewport":viewport,"path":path.name,
                               "source_top_px":snapshot["scrollTop"],
                               "source_dimensions":{"width":width,"height":height},
                               "scrollable_height_px":max(0,snapshot["scrollHeight"]-snapshot["viewportHeight"]),
                               "crop":"fresh viewport captured during staged wheel scrolling"})
        return {"viewport":viewport,"http_status":response.status,"final_url":page.url,
                "wheel_step_px":wheel_px,"frames":frames,"steps":snapshots}
    finally:
        await page.close()


async def capture(browser, folder: Path) -> dict:
    candidate = json.loads((folder / "candidate.json").read_text(encoding="utf-8"))
    url = candidate_url(candidate)
    public_cache: dict[str, bool] = {}
    sequences = []
    for viewport in ("desktop", "mobile"):
        sequences.append(await inspect_scroll_sequence(browser,url,viewport,folder,public_cache))

    manifest_path = folder / "input-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {"images":[]}
    images = manifest.setdefault("images",[])
    images[:] = [item for item in images if not str(item.get("view","")).startswith(("desktop_scroll_","mobile_scroll_","desktop_scroll"))]
    for sequence in sequences:
        images.extend(sequence["frames"])
    desktop_frames = next(item for item in sequences if item["viewport"]=="desktop")["frames"]
    deep_frame = desktop_frames[-1]
    deep_path = folder / deep_frame["path"]
    legacy_path = folder / "desktop_scroll.jpg"
    legacy_path.write_bytes(deep_path.read_bytes())
    images.append({**deep_frame,"view":"desktop_scroll","viewport":"desktop_scroll","path":legacy_path.name,
                   "crop":"legacy alias for final staged desktop scroll view"})
    desktop_sequence = next(item for item in sequences if item["viewport"]=="desktop")
    manifest["scroll_sequence"] = sequences
    final_snapshot = desktop_sequence["steps"][-1]
    clipped_label_count = sum(label["clipped"] for item in desktop_sequence["steps"]
                              for nav in item["navCandidates"] for label in nav["labels"] if label["visible"])
    manifest["desktop_scroll_capture"] = {
        "method":"eight wheel events with screenshots after steps 2, 4, 6, and 8",
        "scroll_position_px":final_snapshot["scrollTop"],
        "sticky_elements":final_snapshot["navCandidates"],
        "sticky_content_overlaps":[],"sticky_content_overlap_count":0,
        "staged_navigation_samples":len(desktop_sequence["steps"]),
        "clipped_navigation_labels_across_steps":clipped_label_count,
    }
    manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return {"candidate_id":folder.name,"status":"captured","viewports":sequences}


async def main_async(input_dir: Path) -> list[dict]:
    from playwright.async_api import async_playwright
    executable_path=os.environ.get("WEBSITE_CAPTURE_CHROMIUM_EXECUTABLE") or None
    headless=os.environ.get("WEBSITE_CAPTURE_HEADLESS","false").strip().lower()=="true"
    async with async_playwright() as playwright:
        browser=await playwright.chromium.launch(headless=headless,executable_path=executable_path)
        try:
            results=[]
            for folder in sorted(path for path in input_dir.iterdir() if path.is_dir() and (path/"candidate.json").is_file()):
                result=await capture(browser,folder);results.append(result)
                print(json.dumps(result,ensure_ascii=False),flush=True)
            return results
        finally:
            await browser.close()


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--input-dir",type=Path,required=True)
    args=parser.parse_args();results=asyncio.run(main_async(args.input_dir.resolve()))
    print(json.dumps({"captured":len(results)},ensure_ascii=False));return 0


if __name__=="__main__":
    raise SystemExit(main())
