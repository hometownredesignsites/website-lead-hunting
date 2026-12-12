#!/usr/bin/env python3
"""Recapture a candidate's desktop and mobile pages for an uncertain visual retry."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from PIL import Image

try:
    from .lead_hunt import host_of, public_host
    from .prepare_chatgpt_visual_review import load_candidate
    from .page_flow import inspect_page_flow
except ImportError:
    from lead_hunt import host_of, public_host
    from prepare_chatgpt_visual_review import load_candidate
    from page_flow import inspect_page_flow


VIEWPORTS = {
    # Match the exact crop dimensions consumed by prepare_chatgpt_visual_review.py.
    "desktop": {"width": 1440, "height": 900},
    "mobile": {"width": 390, "height": 844},
}
MIN_VERIFIED_SCROLL_PX = 150
MIN_SHORT_PAGE_SCROLL_PX = 75
PAGE_DOWN_ATTEMPTS = 2
NAVIGATION_ATTEMPTS = 3
NAVIGATION_COMMIT_TIMEOUT_MS = 20_000
DOMCONTENTLOADED_TIMEOUT_MS = 10_000
NAVIGATION_BACKOFF_MS = (1_000, 2_000)
PUBLIC_HOST_DNS_TIMEOUT_SECONDS = 8


def response_diagnostics(response) -> dict[str, str]:
    if response is None:
        return {}
    headers = response.headers
    names = (
        "server",
        "date",
        "retry-after",
        "x-request-id",
        "x-hcdn-request-id",
        "x-hcdn-cache-status",
    )
    return {name: headers[name] for name in names if name in headers}


class NavigationFailure(RuntimeError):
    def __init__(self, viewport_name: str, url: str, attempts: list[dict]):
        last_error = (
            attempts[-1].get("error", "unknown navigation failure")
            if attempts else "unknown navigation failure"
        )
        super().__init__(
            f"{viewport_name} navigation did not stabilize after {len(attempts)} attempt(s): {last_error}"
        )
        self.diagnostics = {
            "viewport": viewport_name,
            "requested_url": url,
            "attempts": attempts,
        }


async def navigate_with_retries(
    page, url: str, viewport_name: str
) -> tuple[object, list[dict]]:
    attempts: list[dict] = []
    for attempt_number in range(1, NAVIGATION_ATTEMPTS + 1):
        started = time.monotonic()
        started_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        response = None
        stage = "response_commit"
        domcontentloaded = False
        ready_state = None
        commit_elapsed_ms = None
        domcontentloaded_elapsed_ms = None
        try:
            response = await page.goto(
                url,
                wait_until="commit",
                timeout=NAVIGATION_COMMIT_TIMEOUT_MS,
            )
            if response is None:
                raise RuntimeError("Website navigation returned no main-document response")
            if response.status == 429:
                retry_after = response.headers.get("retry-after", "")
                raise RuntimeError(
                    "Website returned HTTP 429 Too Many Requests "
                    f"(Retry-After: {retry_after or 'not provided'})."
                )
            if response.status >= 500:
                raise RuntimeError(f"Website returned HTTP {response.status} during recapture")
            if response.status >= 400:
                raise RuntimeError(
                    f"Website returned non-retryable HTTP {response.status} during recapture"
                )

            commit_elapsed_ms = round((time.monotonic() - started) * 1000)
            stage = "domcontentloaded"
            load_started = time.monotonic()
            try:
                await page.wait_for_load_state(
                    "domcontentloaded",
                    timeout=DOMCONTENTLOADED_TIMEOUT_MS,
                )
                domcontentloaded = True
                domcontentloaded_elapsed_ms = round((time.monotonic() - load_started) * 1000)
            except Exception as load_error:
                domcontentloaded_elapsed_ms = round((time.monotonic() - load_started) * 1000)
                try:
                    ready_state = await page.evaluate("() => document.readyState")
                except Exception as state_error:
                    raise RuntimeError(
                        "Main document committed, but DOMContentLoaded timed out and "
                        f"document.readyState could not be read: {state_error}"
                    ) from load_error
                if ready_state not in {"interactive", "complete"}:
                    raise RuntimeError(
                        "Main document committed, but remained in "
                        f"document.readyState={ready_state!r} after the bounded "
                        f"DOMContentLoaded wait: {load_error}"
                    ) from load_error
                stage = "document_ready_state"

            attempts.append({
                "attempt": attempt_number,
                "started_at": started_at,
                "status": "ready",
                "stage": stage,
                "elapsed_ms": round((time.monotonic() - started) * 1000),
                "response_commit_ms": commit_elapsed_ms,
                "domcontentloaded_wait_ms": domcontentloaded_elapsed_ms,
                "http_status": response.status,
                "final_url": page.url,
                "response_headers": response_diagnostics(response),
                "domcontentloaded": domcontentloaded,
                "document_ready_state": ready_state,
            })
            return response, attempts
        except Exception as exc:
            # Respect explicit 4xx responses, especially 429, rather than
            # adding requests during a site rate limit. Network errors,
            # navigation timeouts, and 5xx responses can be transient.
            retryable_status = (
                response is None
                or response.status >= 500
                or stage != "response_commit"
            )
            if response is not None and 400 <= response.status < 500:
                retryable_status = False
            backoff_ms = (
                NAVIGATION_BACKOFF_MS[attempt_number - 1]
                if attempt_number <= len(NAVIGATION_BACKOFF_MS)
                else None
            )
            will_retry = retryable_status and attempt_number < NAVIGATION_ATTEMPTS
            attempts.append({
                "attempt": attempt_number,
                "started_at": started_at,
                "status": "failed",
                "stage": stage,
                "elapsed_ms": round((time.monotonic() - started) * 1000),
                "response_commit_ms": commit_elapsed_ms,
                "domcontentloaded_wait_ms": domcontentloaded_elapsed_ms,
                "http_status": response.status if response is not None else None,
                "final_url": page.url,
                "response_headers": response_diagnostics(response),
                "document_ready_state": ready_state,
                "error_type": type(exc).__name__,
                "error": str(exc)[:1000],
                "retry_scheduled": will_retry,
                "backoff_ms": backoff_ms if will_retry else None,
            })
            if not will_retry:
                raise NavigationFailure(viewport_name, url, attempts) from exc
            await page.wait_for_timeout(backoff_ms)

    raise NavigationFailure(viewport_name, url, attempts)


def candidate_url(candidate: dict) -> str:
    url = str(candidate.get("final_url") or candidate.get("canonical_url") or "").strip()
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise ValueError("Candidate website URL is invalid") from exc
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("Candidate website URL must be an HTTP or HTTPS URL")
    return url


async def capture_viewport(browser, url: str, viewport_name: str, output_dir: Path) -> dict:
    viewport = VIEWPORTS[viewport_name]
    page = await browser.new_page(viewport=viewport, device_scale_factor=1)
    public_host_cache: dict[str, bool] = {}

    async def is_public(host: str | None) -> bool:
        normalized = (host or "").lower().rstrip(".")
        if normalized not in public_host_cache:
            # DNS resolution may block. Keep it off the event loop because
            # this check runs inside Playwright's async request handler.
            try:
                public_host_cache[normalized] = await asyncio.wait_for(
                    asyncio.to_thread(public_host, normalized),
                    timeout=PUBLIC_HOST_DNS_TIMEOUT_SECONDS,
                )
            except asyncio.TimeoutError as exc:
                raise RuntimeError(
                    f"Public-host DNS check timed out for {normalized} "
                    f"after {PUBLIC_HOST_DNS_TIMEOUT_SECONDS} seconds"
                ) from exc
        return public_host_cache[normalized]

    async def guard_public_requests(route):
        request_url = route.request.url
        try:
            parts = urlsplit(request_url)
        except ValueError:
            await route.abort()
            return
        if parts.scheme in {"http", "https"}:
            if not parts.hostname or not await is_public(parts.hostname):
                await route.abort()
                return
        await route.continue_()

    async def inspect_page_flow_resilient() -> dict:
        """Retry page-flow inspection when a same-tab navigation replaces JS context.

        Some sites perform a delayed canonical-host or client-side redirect after
        DOMContentLoaded. A screenshot may already have been captured when that
        navigation invalidates Playwright's execution context. Retry briefly,
        then preserve the screenshot and use the existing user-like scroll
        fallback instead of failing the entire candidate.
        """
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                return await inspect_page_flow(page)
            except Exception as exc:
                message = str(exc).casefold()
                navigation_race = any(marker in message for marker in (
                    "execution context was destroyed",
                    "most likely because of a navigation",
                    "frame was detached",
                    "cannot find context with specified id",
                ))
                if not navigation_race:
                    raise
                last_error = exc
                if attempt < 2:
                    try:
                        await page.wait_for_load_state("domcontentloaded", timeout=5000)
                    except Exception:
                        pass
                    await page.wait_for_timeout(250 * (attempt + 1))

        fallback = {
            "analysis_status": "uncertain",
            "viewport": {"width": viewport["width"], "height": viewport["height"]},
            "meaningful_image_count": 0,
            "first_content_image": None,
            "content_images": [],
            "first_contact_form": None,
            "hero_media": {"status": "uncertain", "prominent_media_count": 0,
                           "media_candidates": []},
            "buttons": [],
            "note": ("Page-flow inspection was interrupted by navigation after bounded retries; "
                     "screenshots were retained and capture targeting used user-like scrolling. "
                     f"Last error: {last_error}"),
        }
        return fallback

    await page.route("**/*", guard_public_requests)
    try:
        if not await is_public(host_of(url)):
            raise ValueError("Candidate website host is not a publicly routable host")
        response, navigation_attempts = await navigate_with_retries(page, url, viewport_name)
        final_url = page.url
        if not await is_public(host_of(final_url)):
            raise ValueError("Website redirected to a non-public host")
        try:
            await page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        try:
            await page.evaluate("() => document.fonts.ready.then(() => true)")
        except Exception:
            pass

        # Save the true top viewport, then scroll as a user would. Keyboard Page
        # Down and wheel input also work with sites that use a nested scroller,
        # where window.scrollTo() can report zero movement.
        output_dir.mkdir(parents=True, exist_ok=True)
        top_target = output_dir / f"{viewport_name}_top.png"
        mid_target = output_dir / f"{viewport_name}_mid.png"
        lower_target = output_dir / f"{viewport_name}_lower.png"
        bottom_target = output_dir / f"{viewport_name}_bottom.png"
        await page.screenshot(path=str(top_target), full_page=False, animations="disabled", timeout=45000)
        flow = await inspect_page_flow_resilient()
        top_page_flow = flow
        target_terms = ("project", "portfolio", "gallery", "our work", "recent work", "before", "after",
                        "remodel", "renovation", "service")
        def find_target(images):
            usable = [item for item in images if isinstance(item, dict)
                      and item.get("document_y") is not None
                      and item.get("width", 0) >= 160 and item.get("height", 0) >= 100]
            labeled = [item for item in usable
                       if any(term in " ".join(str(item.get(key) or "") for key in ("alt", "src")).casefold()
                              for term in target_terms)]
            below_fold_labeled = next((item for item in labeled
                                       if item["document_y"] >= viewport["height"] * 0.8), None)
            if below_fold_labeled:
                return below_fold_labeled
            below_fold = next((item for item in usable
                               if item["document_y"] >= viewport["height"] * 0.8), None)
            return below_fold or (labeled[0] if labeled else None)

        target_image = find_target(flow.get("content_images") or [])
        discovery_steps = 0
        # Scroll progressively to trigger lazy loading, then inspect the newly
        # revealed content before deciding where the mid screenshot belongs.
        while target_image is None and discovery_steps < 8:
            await page.keyboard.press("PageDown")
            await page.wait_for_timeout(350)
            discovery_steps += 1
            flow = await inspect_page_flow_resilient()
            target_image = find_target(flow.get("content_images") or [])
        usable_images = [item for item in (flow.get("content_images") or [])
                         if isinstance(item, dict) and item.get("document_y") is not None
                         and item.get("width", 0) >= 160 and item.get("height", 0) >= 100]
        if target_image is None and usable_images:
            target_image = usable_images[0]
        if target_image:
            target_scroll = max(MIN_VERIFIED_SCROLL_PX,
                                int(target_image["document_y"] - viewport["height"] * 0.28))
            await page.evaluate("y => window.scrollTo({top: y, behavior: 'instant'})", target_scroll)
            await page.wait_for_timeout(500)
            capture_target = {
                "type": target_image.get("type", "image"),
                "document_y": target_image["document_y"],
                "alt": target_image.get("alt", ""),
                "scroll_target_px": target_scroll,
                "lazy_load_discovery_steps": discovery_steps,
                "strategy": "first_meaningful_content_image",
            }
        else:
            capture_target = {"strategy": "page_down_fallback", "reason": "no meaningful content image found",
                             "lazy_load_discovery_steps": discovery_steps}
            await page.keyboard.press("PageDown")
            await page.wait_for_timeout(400)
        async def measure_scroll_state() -> dict:
            # Wheel/keyboard input can scroll a cross-origin iframe even when
            # the main document itself stays at y=0. Inspect every Playwright
            # frame so validation measures the same browsing context the user
            # can see, rather than rejecting a visibly scrolled screenshot.
            frame_states = []
            for frame in page.frames:
                try:
                    state = await frame.evaluate("""() => {
                        const roots = [document.scrollingElement,
                            document.documentElement, document.body].filter(Boolean);
                        const uniqueRoots = [...new Set(roots)];
                        const rootMax = Math.max(0, ...uniqueRoots.map(el =>
                            el.scrollHeight - el.clientHeight));
                        const rootY = Math.max(0, ...uniqueRoots.map(el => el.scrollTop));
                        const nested = Array.from(document.querySelectorAll('*'))
                            .filter(el => el.scrollHeight > el.clientHeight + 40 &&
                                ['auto', 'scroll'].includes(getComputedStyle(el).overflowY))
                            .map(el => ({top: el.scrollTop, max: el.scrollHeight - el.clientHeight,
                                tag: el.tagName.toLowerCase(), id: el.id || '',
                                className: typeof el.className === 'string' ? el.className.slice(0, 120) : ''}))
                            .filter(item => item.max > 0);
                        return {windowY: window.scrollY, rootY, nested, rootMax};
                    }""")
                    frame_states.append({"url": frame.url, "name": frame.name, **state})
                except Exception:
                    # Frames may detach or navigate while capture is running.
                    continue

            return {
                "frames": frame_states,
                "windowY": max((int(item.get("windowY") or 0) for item in frame_states), default=0),
                "rootY": max((int(item.get("rootY") or 0) for item in frame_states), default=0),
                "rootMax": max((int(item.get("rootMax") or 0) for item in frame_states), default=0),
                "nested": [
                    {"frame_url": item["url"], **nested}
                    for item in frame_states for nested in item.get("nested", [])
                ],
            }

        def scroll_depth(state: dict) -> int:
            return max(
                int(state.get("windowY") or 0),
                int(state.get("rootY") or 0),
                max((int(item.get("top") or 0) for item in state.get("nested", [])), default=0),
            )

        def scroll_range(state: dict) -> int:
            return max(
                int(state.get("rootMax") or 0),
                max((int(item.get("max") or 0) for item in state.get("nested", [])), default=0),
            )

        def required_scroll(state: dict) -> int:
            # Short pages may not have 150px of scrollable content. Require the
            # full target when available, or require reaching the page end when
            # at least a modest amount of scrolling is possible.
            return min(
                MIN_VERIFIED_SCROLL_PX,
                max(MIN_SHORT_PAGE_SCROLL_PX, scroll_range(state)),
            )

        observed_positions = []
        if target_image:
            observed_positions.append({"method": "content-image-target", **await measure_scroll_state()})
        else:
            await page.evaluate("""() => {
                const body = document.body;
                if (body) { body.setAttribute('tabindex', '-1'); body.focus({preventScroll: true}); }
            }""")

        # A below-the-fold image can exist inside a nested scroll region, where
        # window.scrollTo() reports no movement. Verify the current position and
        # try bounded user-like input even when a content-image target was found.
        needs_more_scroll = (
            not observed_positions
            or scroll_depth(observed_positions[-1]) < required_scroll(observed_positions[-1])
        )
        if needs_more_scroll:
            for method in ("PageDown", "wheel", "wheel"):
                if method == "PageDown":
                    await page.keyboard.press("PageDown")
                else:
                    await page.mouse.move(viewport["width"] // 2, viewport["height"] // 2)
                    await page.mouse.wheel(0, int(viewport["height"] * 0.8))
                await page.wait_for_timeout(350)
                state = await measure_scroll_state()
                observed_positions.append({"method": method, **state})
                if scroll_depth(state) >= required_scroll(state):
                    break

        capture_state = await measure_scroll_state()
        observed_positions.append({"method": "screenshot-capture", **capture_state})
        methods_used = [item["method"] for item in observed_positions
                        if item.get("method") != "screenshot-capture"]
        await page.screenshot(path=str(mid_target), full_page=False, animations="disabled", timeout=45000)
        # Continue with user-like input instead of calling window.scrollTo on
        # the top frame: the active scroll owner may be an embedded frame.
        for _ in range(4):
            before = await measure_scroll_state()
            await page.keyboard.press("PageDown")
            await page.wait_for_timeout(200)
            lower_state = await measure_scroll_state()
            if scroll_depth(lower_state) > scroll_depth(before):
                break
            await page.mouse.move(viewport["width"] // 2, viewport["height"] // 2)
            await page.mouse.wheel(0, int(viewport["height"] * 0.8))
            await page.wait_for_timeout(200)
            lower_state = await measure_scroll_state()
            if scroll_depth(lower_state) > scroll_depth(before):
                break
        await page.wait_for_timeout(400)
        lower_state = await measure_scroll_state()
        await page.screenshot(path=str(lower_target), full_page=False, animations="disabled", timeout=45000)
        for _ in range(4):
            before = await measure_scroll_state()
            await page.keyboard.press("PageDown")
            await page.wait_for_timeout(200)
            bottom_state = await measure_scroll_state()
            if scroll_depth(bottom_state) > scroll_depth(before):
                continue
            await page.mouse.move(viewport["width"] // 2, viewport["height"] // 2)
            await page.mouse.wheel(0, int(viewport["height"] * 0.8))
            await page.wait_for_timeout(200)
            bottom_state = await measure_scroll_state()
            if scroll_depth(bottom_state) <= scroll_depth(before):
                break
        await page.wait_for_timeout(400)
        bottom_state = await measure_scroll_state()
        await page.screenshot(path=str(bottom_target), full_page=False, animations="disabled", timeout=45000)
        final_url = page.url
        if not await is_public(host_of(final_url)):
            raise ValueError("Website redirected to a non-public host during screenshot capture")
        with Image.open(top_target) as image:
            width, height = image.size
            image.verify()
        with Image.open(mid_target) as image:
            if image.size != (viewport["width"], viewport["height"]):
                raise RuntimeError(f"Unexpected {viewport_name} mid screenshot dimensions: {image.size}")
            image.verify()
        with Image.open(lower_target) as image:
            if image.size != (viewport["width"], viewport["height"]):
                raise RuntimeError(f"Unexpected {viewport_name} lower screenshot dimensions: {image.size}")
            image.verify()
        with Image.open(bottom_target) as image:
            if image.size != (viewport["width"], viewport["height"]):
                raise RuntimeError(f"Unexpected {viewport_name} bottom screenshot dimensions: {image.size}")
            image.verify()
        max_observed = max((scroll_depth(state) for state in observed_positions), default=0)
        capture_scroll_px = scroll_depth(capture_state)
        available_scroll_px = scroll_range(capture_state)
        minimum_required_scroll_px = required_scroll(capture_state)
        return {
            "status": "captured",
            "viewport": viewport_name,
            "width": width,
            "height": height,
            "bytes": sum(path.stat().st_size for path in
                          (top_target, mid_target, lower_target, bottom_target)),
            "http_status": response.status,
            "final_url": final_url,
            "navigation_attempts": navigation_attempts,
            "path": top_target.name,
            "mid_path": mid_target.name,
            "lower_path": lower_target.name,
            "bottom_path": bottom_target.name,
            "lower_capture_scroll_px": scroll_depth(lower_state),
            "bottom_capture_scroll_px": scroll_depth(bottom_state),
            "page_flow": top_page_flow,
            "page_flow_analysis_status": top_page_flow.get("analysis_status", "complete"),
            "hero_media": top_page_flow.get("hero_media", {}),
            "mid_capture_target": capture_target,
            "scroll_validation": {
                "method": "+".join(methods_used),
                "max_window_scroll_px": int(capture_state.get("windowY", 0)),
                "max_observed_scroll_px": max_observed,
                "capture_scroll_px": capture_scroll_px,
                "scrollable_range_px": available_scroll_px,
                "minimum_required_scroll_px": minimum_required_scroll_px,
                "verified": (available_scroll_px >= MIN_SHORT_PAGE_SCROLL_PX
                             and capture_scroll_px >= minimum_required_scroll_px),
                "positions": observed_positions,
            },
        }
    finally:
        await page.close()


async def recapture(url: str, output_dir: Path) -> dict:
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        executable_path = os.environ.get("WEBSITE_CAPTURE_CHROMIUM_EXECUTABLE") or None
        headless = os.environ.get("WEBSITE_CAPTURE_HEADLESS", "false").strip().lower() == "true"
        browser = await playwright.chromium.launch(
            headless=headless, executable_path=executable_path)
        try:
            results = []
            for viewport_name in ("desktop", "mobile"):
                try:
                    results.append(await capture_viewport(browser, url, viewport_name, output_dir))
                except Exception as exc:
                    diagnostics = getattr(exc, "diagnostics", None) or {}
                    diagnostics["completed_viewports"] = results
                    exc.diagnostics = diagnostics
                    raise
            return {"status": "captured", "screenshots": results}
        finally:
            await browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    candidate = load_candidate(args.run_dir, args.candidate_id)
    url = candidate_url(candidate)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    try:
        result = asyncio.run(recapture(url, args.output_dir.resolve()))
    except Exception as exc:
        result = {
            "status": "failed",
            "candidate_id": args.candidate_id,
            "requested_url": url,
            "error_type": type(exc).__name__,
            "error": str(exc)[:2000],
        }
        diagnostics = getattr(exc, "diagnostics", None)
        if diagnostics:
            result["navigation"] = diagnostics
        (args.output_dir / "recapture-manifest.json").write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps(result, indent=2))
        raise
    result.update({"candidate_id": args.candidate_id, "requested_url": url})
    (args.output_dir / "recapture-manifest.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
