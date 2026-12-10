#!/usr/bin/env python3
"""Probe a public site's mobile navigation toggle without following menu links."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

try:
    from .lead_hunt import public_host
except ImportError:
    from lead_hunt import public_host


VIEWPORT = {"width": 390, "height": 844}
TOGGLE_SELECTOR = 'button,[role="button"],summary'


def _valid_public_url(value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("The candidate URL must be HTTP or HTTPS.")
    if not public_host(parts.hostname):
        raise ValueError("The candidate host is not publicly routable.")
    return value


async def _inspect(page) -> dict:
    return await page.evaluate("""() => {
      const visible = el => {
        const r = el.getBoundingClientRect(), s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.display !== 'none' &&
          s.visibility !== 'hidden' && Number(s.opacity || 1) > 0 &&
          r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
      };
      const navs = [...document.querySelectorAll('nav,[role="navigation"]')];
      const visibleLinks = root => [...root.querySelectorAll('a[href],button,[role="link"]')]
        .filter(visible).map(el => ({text:(el.innerText || el.getAttribute('aria-label') || el.title || '').trim().slice(0,100),
          href:el.getAttribute('href') || '', tag:el.tagName.toLowerCase()})).slice(0,30);
      const potentialToggles = [...document.querySelectorAll('button,[role="button"],summary')]
        .filter(visible).map((el, index) => {
          const label = [el.innerText,el.getAttribute('aria-label'),el.title,el.id,el.className,
            el.getAttribute('aria-controls'),el.getAttribute('data-bs-target'),el.getAttribute('data-target')]
            .filter(Boolean).join(' ').replace(/\\s+/g,' ').trim().slice(0,240);
          const r = el.getBoundingClientRect();
          const inHeader = !!el.closest('header,[role="banner"],nav');
          const hasSvg = !!el.querySelector('svg');
          const semantic = /menu|navigation|hamburger|nav[-_ ]?(?:toggle|trigger)/i.test(label) ||
            (inHeader && (el.hasAttribute('aria-controls') || el.hasAttribute('aria-expanded'))) ||
            /menu|nav[-_ ]?(?:toggle|trigger)/i.test(String(el.className || '') + ' ' + el.id);
          const iconButton = inHeader && hasSvg && r.top < innerHeight * .35 && r.width < 100 && r.height < 100;
          return {el,index,label,score:semantic ? 3 : iconButton ? 1 : 0,
            expanded:el.getAttribute('aria-expanded'), controls:el.getAttribute('aria-controls'),
            inHeader, hasSvg, box:{x:Math.round(r.x),y:Math.round(r.y),width:Math.round(r.width),height:Math.round(r.height)}};
        }).filter(x => x.score > 0);
      const iconOnlyCount = potentialToggles.filter(x => x.score === 1).length;
      const toggles = potentialToggles.filter(x => x.score >= 3 || (x.score === 1 && iconOnlyCount === 1))
        .sort((a,b) => b.score-a.score);
      const summaries = toggles.slice(0,8).map(({el,index,label,score,expanded,controls,inHeader,hasSvg,box}) =>
        ({index,label,score,expanded,controls,inHeader,hasSvg,box}));
      const controlRoots = toggles.flatMap(({el}) => {
        const ids = [el.getAttribute('aria-controls'), el.getAttribute('data-bs-target'),
          el.getAttribute('data-target')].filter(Boolean).flatMap(value =>
            value.split(',').map(part => part.trim().replace(/^#/, '')).filter(Boolean));
        return ids.map(id => document.getElementById(id)).filter(Boolean);
      });
      const menuRoots = [...document.querySelectorAll('[id],[class]')].filter(el =>
        /menu|navigation|navbar|nav[-_ ]?(?:links|items)/i.test(String(el.id || '') + ' ' + String(el.className || '')));
      const allRoots = [...new Set([...navs, ...controlRoots, ...menuRoots])];
      const visibleNavLinks = [...new Map(allRoots.flatMap(visibleLinks).map(link =>
        [`${link.tag}|${link.href}|${link.text}`, link])).values()];
      return {title:document.title,url:location.href,navCount:navs.length,
        visibleNavLinks, toggleCandidates:summaries};
    }""")


async def capture(url: str, output_dir: Path) -> dict:
    url = _valid_public_url(url)
    output_dir.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page(viewport=VIEWPORT, device_scale_factor=1)
        async def guard(route):
            parts = urlsplit(route.request.url)
            if parts.scheme not in {"http", "https"} or not parts.hostname or not public_host(parts.hostname):
                await route.abort()
            else:
                await route.continue_()
        await page.route("**/*", guard)
        result = {"status":"not_assessed", "method":"mobile_viewport_safe_menu_toggle_probe",
                  "viewport":VIEWPORT, "url":url, "candidate_control":None,
                  "before":None, "after":None, "evidence":""}
        try:
            response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            if response is None:
                raise RuntimeError("No main-document response was received.")
            if response.status == 429:
                result.update(status="rate_limited", evidence="HTTP 429 prevented a valid mobile navigation check.")
                return result
            await page.wait_for_timeout(500)
            before = await _inspect(page)
            result["before"] = before
            candidates = before.get("toggleCandidates") or []
            if not candidates:
                result["status"] = "no_mobile_menu_toggle_detected"
                result["evidence"] = ("No visible semantic or header icon menu toggle was found; "
                                      f"{len(before.get('visibleNavLinks') or [])} navigation links were already visible.")
                return result
            selected = candidates[0]
            result["candidate_control"] = {k:v for k,v in selected.items() if k != "index"}
            # Re-resolve the ranked control from its observable attributes, never by stale DOM index.
            label = str(selected.get("label") or "")
            candidates_loc = page.locator(TOGGLE_SELECTOR)
            locator = None
            for idx in range(await candidates_loc.count()):
                item = candidates_loc.nth(idx)
                if not await item.is_visible():
                    continue
                props = await item.evaluate("el => [el.innerText,el.getAttribute('aria-label'),el.title,el.id,String(el.className||''),el.getAttribute('aria-controls'),el.getAttribute('data-bs-target'),el.getAttribute('data-target')].filter(Boolean).join(' ').replace(/\\s+/g,' ').trim().slice(0,240)")
                if props == label:
                    locator = item
                    break
            if locator is None:
                result["status"] = "probe_unresolved"
                result["evidence"] = "A mobile navigation toggle was identified but could not be safely resolved for clicking."
                return result
            try:
                await locator.click(timeout=2500)
                await page.wait_for_timeout(300)
                after = await _inspect(page)
                result["after"] = after
                nav_links_before = len(before.get("visibleNavLinks") or [])
                nav_links_after = len(after.get("visibleNavLinks") or [])
                old_expanded = selected.get("expanded")
                new_toggle = (after.get("toggleCandidates") or [{}])[0]
                expanded_now = new_toggle.get("expanded")
                page_changed = after.get("url") != before.get("url")
                opened = (not page_changed and (
                    (old_expanded != expanded_now and expanded_now in {"true", "1"}) or
                    nav_links_after > nav_links_before))
                if page_changed and not opened:
                    result["status"] = "probe_navigated_away"
                    result["evidence"] = ("The selected control navigated to another page instead of exposing a mobile menu; "
                                          "the destination was not used as menu evidence.")
                elif opened and nav_links_after > 0:
                    await page.screenshot(path=str(output_dir / "mobile_navigation_open.png"),
                                          full_page=False, animations="disabled", timeout=20000)
                    result["status"] = "menu_opened_with_visible_links"
                    result["evidence"] = f"Tapping the mobile menu control exposed {nav_links_after} visible navigation link/control(s)."
                elif nav_links_before == 0 and nav_links_after == 0 and not opened:
                    result["status"] = "confirmed_unusable"
                    result["evidence"] = ("Tapping the identified mobile menu control caused no observable expanded state or visible "
                                          "navigation link/control; no usable mobile navigation was available before or after the tap.")
                elif opened:
                    await page.screenshot(path=str(output_dir / "mobile_navigation_open.png"),
                                          full_page=False, animations="disabled", timeout=20000)
                    result["status"] = "menu_opened_without_detectable_links"
                    result["evidence"] = "The mobile control changed state but no visible navigation link/control was detected after opening."
                else:
                    result["status"] = "inconclusive"
                    result["evidence"] = ("The menu control did not provide enough observable state to establish a failure; "
                                          f"visible navigation links changed from {nav_links_before} to {nav_links_after}.")
            except Exception as exc:
                result["status"] = "confirmed_unusable"
                result["evidence"] = f"Tapping the identified mobile menu control failed: {type(exc).__name__}."
        except Exception as exc:
            result["status"] = "probe_error"
            result["evidence"] = f"Mobile navigation probe failed: {type(exc).__name__}."
        finally:
            await browser.close()
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    result = asyncio.run(capture(args.url, args.output_dir))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "mobile-navigation-audit.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status":result.get("status"), "evidence":result.get("evidence"),
                      "screenshot":str(args.output_dir / "mobile_navigation_open.png")
                      if (args.output_dir / "mobile_navigation_open.png").is_file() else None}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
