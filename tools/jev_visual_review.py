#!/usr/bin/env python3
"""Score validated website screenshots with three Jev visual judgments."""
from __future__ import annotations

import argparse
import base64
import json
import os
import statistics
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image, ImageOps

from prepare_chatgpt_visual_review import load_candidate, script_audit_summary
from visual_factor_scoring import normalize_and_score


API_URL = "https://api.typesafe.ai/v1/systemone"
VISUAL_FACTORS = {
    "hero_imagery": "Judge whether relevant, compelling first-view imagery supports the business and its main message.",
    "image_quality": "Judge only visible blur, pixelation, stretching, poor crops, or repeated weak imagery.",
    "design_freshness": ("Assess the whole design. Strong branding or imagery does not cancel dated structure. Concrete cues include fixed-width content with broad unused margins, dense content, small controls, dated graphics, and old-fashioned structure. Moderate requires multiple cues across at least two areas; preference alone is not a defect."),
    "readability": "Judge actual legibility at the shown viewports: contrast, text size, long lines, dense paragraphs, and small labels. Count these when reading, scanning, or tapping is difficult.",
    "layout_mobile": "Judge hierarchy, content density, viewport use, control size, clipping, overlap, and mobile usability. Margins count when paired with constrained or cramped content; whitespace alone does not.",
}
LEVELS = {
    "none": "No meaningful issue visible.",
    "minor": "One isolated weakness with little effect on trust or use.",
    "moderate": "A clear, material issue or multiple concrete cues affecting use.",
    "severe": "A pervasive issue materially harming trust, legibility, navigation, or use.",
}
POINTS = {"none": 0, "minor": 5, "moderate": 25, "severe": 50}
SCREEN_NAMES = (
    "desktop_top", "desktop_mid", "mobile_top", "mobile_mid",
    "desktop_bottom", "mobile_bottom",
)


def request_jev(api_key: str, state: dict, assets: dict) -> dict:
    questions = {
        factor: {
            "type": "choice",
            "instructions": f"Rate {factor}. {rule} Consider all six screenshots in state; use the lower-page views to assess contact, service, and footer content.",
            "criteria": LEVELS,
        }
        for factor, rule in VISUAL_FACTORS.items()
    }
    body = {"model": "jev-latest", "state": state, "assets": assets, "questions": questions}
    request = Request(API_URL, data=json.dumps(body).encode("utf-8"), headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "TypeSafe-Danger-Zone-Images": "true",
    }, method="POST")
    try:
        with urlopen(request, timeout=120) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"Jev API returned HTTP {exc.code}; response details suppressed.") from None
    except URLError as exc:
        raise RuntimeError(f"Jev API connection failed ({type(exc.reason).__name__}); details suppressed.") from None


def evaluate(record: dict, screenshot_dir: Path, api_key: str, replicate_count: int = 3,
             audit_factor_assessments: dict | None = None) -> dict:
    refs, assets = {}, {}
    prepared = []
    for name in SCREEN_NAMES:
        path = screenshot_dir / f"{name}.jpg"
        if not path.is_file():
            raise FileNotFoundError(f"Required Jev screenshot is missing: {name}.jpg")
        # The API rejects images above 1568px on either axis and caps the
        # expanded request at 32 MiB. Re-export consistently as baseline JPEG.
        with Image.open(path) as original:
            image = ImageOps.exif_transpose(original).convert("RGB")
            image.thumbnail((1568, 1568), Image.Resampling.LANCZOS)
            image.save(path, format="JPEG", quality=86, optimize=True, progressive=False)
        prepared.append(path)
        ref = f"jev-{uuid.uuid4()}"
        refs[name] = ref
        assets[ref] = {"type": "image", "format": "jpg", "data_base64": base64.b64encode(path.read_bytes()).decode("ascii")}
    if sum(path.stat().st_size for path in prepared) * 4 // 3 > 30 * 1024 * 1024:
        raise ValueError("Prepared Jev screenshots exceed the safe request-size budget.")
    state = {
        "business": record.get("business_name"),
        "website": record.get("final_url") or record.get("canonical_url"),
        "screenshots": refs,
        "instruction": "Judge only these six screenshots. The four top/mid screenshots match ChatGPT's capture set; desktop_bottom and mobile_bottom add lower-page evidence. Do not browse or infer unseen content.",
    }
    audit = script_audit_summary(record)
    results, scores = [], []
    for replicate in range(1, replicate_count + 1):
        response = request_jev(api_key, state, assets)
        answers = response.get("answers") or {}
        factors = {}
        for factor in VISUAL_FACTORS:
            answer = answers.get(factor) or {}
            severity = answer.get("choice")
            if severity not in POINTS:
                raise ValueError(f"Jev returned no recognized {factor} severity.")
            factors[factor] = {
                "state": "assessed", "severity": severity,
                "source": "screenshots",
                "evidence": (f"Jev selected {severity}; confidence={answer.get('confidence')}; "
                             f"probabilities={json.dumps(answer.get('probabilities') or {}, sort_keys=True)}."),
            }
        inherited_audit = audit_factor_assessments or {}
        if isinstance(inherited_audit.get("broken_images"), dict) and isinstance(inherited_audit.get("interactions"), dict):
            factors["broken_images"] = inherited_audit["broken_images"]
            factors["interactions"] = inherited_audit["interactions"]
        else:
            images = audit.get("broken_images") or {}
            failed_images = int(images.get("failed_image_count", 0) or 0)
            if failed_images:
                severity = "severe" if failed_images >= 3 else "moderate"
                factors["broken_images"] = {"state": "assessed", "severity": severity,
                    "source": "script_audit",
                    "evidence": f"The source-backed script audit confirmed {failed_images} broken image(s)."}
            elif images.get("status") in {"clear", "sampled"}:
                factors["broken_images"] = {"state": "assessed", "severity": "none",
                    "source": "script_audit", "evidence": "The existing script audit found no confirmed broken images."}
            elif images.get("screenshot_fallback_allowed"):
                factors["broken_images"] = {"state": "assessed", "severity": "none",
                    "source": "screenshots_and_script_audit",
                    "evidence": "The script audit found no confirmed failures, and Jev saw no visibly broken image in the six supplied views; uncaptured image requests remain unverified."}
            else:
                factors["broken_images"] = {"state": "uncertain", "severity": None,
                    "source": "script_audit", "evidence": "The existing script audit did not establish a clean broken-image result."}
            interaction = (audit.get("broken_links_and_interactions") or {}).get("interactions") or {}
            links = audit.get("broken_links_and_interactions") or {}
            failed_controls = list(interaction.get("findings") or [])
            broken_links = list(links.get("broken_internal_links") or [])
            broken_anchors = list(links.get("broken_same_page_anchors") or [])
            issue_count = len(failed_controls) + len(broken_links) + len(broken_anchors)
            available = interaction.get("available_count")
            tested = int(interaction.get("tested_count", 0) or 0)
            audit_complete = (links.get("status") in {"clear", "issues_found"}
                              and interaction.get("status") in {"clear", "issues_found", "not_applicable"}
                              and (available is None or available <= tested))
            if interaction.get("status") == "not_applicable" and tested == 0 and not failed_controls and not issue_count:
                factors["interactions"] = {"state": "not_applicable", "severity": None,
                    "source": "script_audit", "evidence": "The existing audit found no safe controls to test."}
            elif audit_complete:
                severity = "none" if not issue_count else "severe" if issue_count >= 3 else "moderate"
                evidence = ("The completed script audit found no failed tested controls, broken internal links, or broken same-page anchors."
                            if not issue_count else
                            f"The completed script audit found {len(failed_controls)} failed interaction control(s), {len(broken_links)} broken internal link(s), and {len(broken_anchors)} broken same-page anchor(s).")
                factors["interactions"] = {"state": "assessed", "severity": severity,
                    "source": "script_audit", "evidence": evidence}
            else:
                factors["interactions"] = {"state": "uncertain", "severity": None,
                    "source": "script_audit", "evidence": "The existing interaction audit was incomplete."}
        scored = normalize_and_score(factors, audit)
        if scored.get("errors") or scored.get("score") is None:
            raise ValueError("Jev scorecard is incomplete or uncertain; no fallback to ChatGPT is applied.")
        scores.append(scored["score"])
        results.append({"replicate": replicate, "model": response.get("model"),
                        "usage": response.get("usage"), "answers": answers,
                        "scoring": scored})
    mean = statistics.mean(scores)
    score = int(mean + 0.5)
    verdict = "pass" if score < 50 else "medium" if score < 75 else "high"
    return {
        "provider": "Jev", "model": results[-1].get("model"),
        "status": "passed", "replicates_required": replicate_count,
        "replicates_completed": len(results), "replicate_scores": scores,
        "mean_score": mean, "score": score, "verdict": verdict,
        "replicates": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--screenshot-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    key = os.environ.get("JEVMODEL_API_KEY", "").strip()
    if not key:
        parser.error("JEVMODEL_API_KEY secret is required when Jev assessment is enabled.")
    record = load_candidate(args.run_dir, args.candidate_id)
    result = evaluate(record, args.screenshot_dir, key)
    result["candidate_id"] = args.candidate_id
    result["website_url"] = record.get("final_url") or record.get("canonical_url")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"candidate_id": args.candidate_id, "replicate_scores": result["replicate_scores"],
                      "mean_score": result["mean_score"], "verdict": result["verdict"],
                      "model": result["model"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
