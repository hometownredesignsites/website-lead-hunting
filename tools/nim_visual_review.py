#!/usr/bin/env python3
"""Score validated website screenshots with three NIM visual judgments."""
from __future__ import annotations

import argparse
import base64
from io import BytesIO
import json
import os
import statistics
import time
import uuid
import re
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PIL import Image, ImageOps

from prepare_chatgpt_visual_review import load_candidate, script_audit_summary
from nim_visual_cue_calibration import CUE_QUESTIONS, cue_factor_severities, make_cue_prompt
from visual_factor_scoring import (
    ASSESSMENT_VERSION, apply_mobile_content_overflow_evidence, broken_image_severity,
    classify_broken_image_audit, normalize_and_score,
)
from visual_replicate_aggregation import choose_aggregate_score


API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
VISUAL_FACTORS = {
    "hero_imagery": "Judge whether relevant, compelling first-view imagery supports the business and its main message. Consider both desktop_top and mobile_top; do not infer missing media from a blank or partially loaded capture.",
    "image_quality": "Judge only visible blur, pixelation, stretching, poor crops, or repeated weak imagery. Do not infer quality from filenames or dimensions.",
    "design_freshness": ("Assess the whole visible design and whether it feels current and professionally composed. Strong branding or imagery does not cancel concrete usability or dated-design problems. Concrete dated cues can include cramped fixed-width content with wasted margins, dense text, small controls, dated graphics, or old-fashioned structure, but require clearly visible evidence. For each replicate, include `Dated patterns: <semicolon-separated pattern descriptions>; Major areas: <semicolon-separated areas>` in the design-freshness evidence. Use only these areas: header/navigation, hero, main content, gallery/portfolio, services, footer/contact; use none when no dated identity is visible. Distinct pattern families include gradient/gloss/3D treatment, dated logo/graphics, legacy saturated color blocking, traditional/decorative typography, dated navigation/controls, dated dividers/gallery styling, and rigid/legacy layout. Do not count synonyms, a palette preference, or a type preference alone. A pervasive dated identity is confirmed in a replicate only with at least three distinct pattern families across at least two areas; at least two of the three replicates must confirm it for the aggregate High floor. A coherent contemporary layout with clear hierarchy, considered spacing/type, responsive navigation, and polished components is none even if the palette is dark, minimal, or distinctive. Do not call modern full-width sections, dark themes, or broad margins dated by themselves. Name screenshot areas and user impact; preference alone is not a defect."),
    "readability": "Judge actual legibility at the shown viewports: contrast, text size, long lines, dense paragraphs, and small labels. Count these only when reading, scanning, or tapping is difficult.",
    "layout_mobile": "Judge hierarchy, content density, viewport use, control size, clipping, overlap, and mobile usability. Margins count when paired with constrained or cramped content; whitespace alone does not. Do not treat a suspiciously blank capture as proof of a layout defect.",
}
LEVELS = {
    "none": "No meaningful issue visible.",
    "minor": "One isolated weakness with little effect on trust or use.",
    "moderate": "A clear, material issue or multiple concrete cues affecting use.",
    "severe": "A pervasive issue materially harming trust, legibility, navigation, or use.",
}
POINTS = {"none": 0, "minor": 5, "moderate": 25, "severe": 50}
SCREEN_NAMES = ("desktop_top", "desktop_mid", "mobile_top", "mobile_mid")


def design_freshness_evidence(cue_answers: dict, cue_evidence: dict,
                              freshness_cue_ids: list[str], justification: str = "") -> str:
    """Keep explicit dated-pattern inventories in the evidence used by the shared scorer."""
    inventory_notes = list(dict.fromkeys(
        str(cue_evidence.get(cue_id) or "").strip()
        for cue_id in freshness_cue_ids
        if cue_answers.get(cue_id) == "yes"
        and "dated patterns:" in str(cue_evidence.get(cue_id) or "").casefold()
        and "major areas:" in str(cue_evidence.get(cue_id) or "").casefold()
    ))
    if inventory_notes:
        return max(inventory_notes, key=len)
    evidence_notes = [
        str(cue_evidence.get(cue_id) or "").strip()
        for cue_id in freshness_cue_ids
        if cue_answers.get(cue_id) == "yes" and str(cue_evidence.get(cue_id) or "").strip()
    ]
    if evidence_notes:
        return "; ".join(evidence_notes[:4])
    return justification or "No dated-design cues were identified in the desktop or mobile views."


def request_nim(api_key: str, state: dict, assets: dict) -> dict:
    prompt = make_cue_prompt(state.get("business", ""), state.get("website", ""),
                             state.get("page_flow_context", "not available"))
    responsive_navigation = state.get("responsive_navigation_audit") or {}
    prompt += (
        "\n\nSHARED RESPONSIVE NAVIGATION EVIDENCE (deterministic browser audit): "
        + json.dumps(responsive_navigation, ensure_ascii=False, separators=(",", ":"))
        + "\nIf status is confirmed_overlap, use cue responsive_header_hitbox_overlap=yes, cite the link/control/width, "
        "and treat layout_mobile as at least moderate. The shared Python scorer applies a minimum 50 Medium score. "
        "This finding does not alone imply the more severe unusable-navigation cue or a High score."
    )
    content = [{"type": "text", "text": prompt}]
    for name in SCREEN_NAMES:
        ref = state["screenshots"][name]
        content.append({"type": "text", "text": f"Screenshot: {name}"})
        content.append({"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + assets[ref]["data_base64"]
        }})
    body = {
        "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.0,
        "top_p": 1.0,
        "max_tokens": 8192,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    request = Request(API_URL, data=json.dumps(body).encode("utf-8"), headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }, method="POST")
    try:
        with urlopen(request, timeout=180) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        retry_after = str(exc.headers.get("Retry-After") or "").strip() if exc.headers else ""
        retry_hint = f"; retry-after={retry_after}" if retry_after.isdigit() else ""
        raise RuntimeError(f"NVIDIA NIM returned HTTP {exc.code}{retry_hint}; response body suppressed.") from None
    except URLError as exc:
        raise RuntimeError(f"NVIDIA NIM connection failed ({type(exc.reason).__name__}).") from None
    if not isinstance(payload, dict):
        raise ValueError("NVIDIA NIM returned an invalid response envelope.")
    choices = payload.get("choices") or []
    if not choices:
        raise ValueError("NVIDIA NIM returned no chat completion choices.")
    message = choices[0].get("message") or {}
    response_text = message.get("content") or ""
    if isinstance(response_text, list):
        response_text = "".join(part.get("text", "") for part in response_text if isinstance(part, dict))
    if not isinstance(response_text, str):
        raise ValueError("NVIDIA NIM returned an invalid response body.")
    parsed = parse_json_object(
        response_text,
        lambda obj: isinstance(obj.get("cue_answers"), dict) or isinstance(obj.get("cue_evidence"), dict),
    )
    cue_answers = parsed.get("cue_answers") or {}
    cue_evidence = parsed.get("cue_evidence") or {}
    if not isinstance(cue_answers, dict) or not isinstance(cue_evidence, dict):
        raise ValueError("NVIDIA NIM cue answers/evidence were not JSON objects.")
    all_cue_ids = [cue_id for questions in CUE_QUESTIONS.values() for cue_id, _ in questions]
    missing = [cue_id for cue_id in all_cue_ids if cue_id not in cue_answers]
    if missing:
        raise ValueError("NVIDIA NIM omitted cue answers: " + ", ".join(missing[:10]))
    for cue_id in all_cue_ids:
        choice = str(cue_answers.get(cue_id) or "").strip().lower()
        if choice not in {"yes", "no", "not_visible"}:
            raise ValueError(f"NVIDIA NIM returned invalid {cue_id} answer.")
        cue_answers[cue_id] = choice
    missing_positive_evidence = [cue_id for cue_id in all_cue_ids
                                 if cue_answers[cue_id] == "yes"
                                 and not str(cue_evidence.get(cue_id) or "").strip()]
    if missing_positive_evidence:
        raise ValueError("NVIDIA NIM omitted evidence for positive cues: "
                         + ", ".join(missing_positive_evidence[:10]))
    freshness_cue_ids = (
        [cue_id for cue_id, _ in CUE_QUESTIONS["design_freshness_desktop"]]
        + [cue_id for cue_id, _ in CUE_QUESTIONS["design_freshness_mobile"]]
    )
    missing_evidence = [cue_id for cue_id in freshness_cue_ids
                        if cue_answers[cue_id] in {"yes", "not_visible"}
                        and not str(cue_evidence.get(cue_id) or "").strip()]
    if missing_evidence:
        raise ValueError("NVIDIA NIM omitted evidence for dated-design cues: " + ", ".join(missing_evidence[:10]))
    evidence_required_ids = ("low_contrast_text", "bottom_dark_text_legibility",
                             "navigation_usability_failure", "scroll_navigation_glitch",
                             "mobile_navigation_clipped", "responsive_header_hitbox_overlap",
                             "mobile_menu_layout_failure",
                             "outdated_copyright_footer_visual")
    missing_evidence = [cue_id for cue_id in evidence_required_ids
                        if cue_answers.get(cue_id) in {"yes", "not_visible"}
                        and not str(cue_evidence.get(cue_id) or "").strip()]
    if missing_evidence:
        raise ValueError("NVIDIA NIM omitted evidence for major usability cues: " + ", ".join(missing_evidence))
    copyright_evidence = str(cue_evidence.get("outdated_copyright_footer_visual") or "")
    copyright_year_matches = [int(value) for value in re.findall(r"\b(?:19|20)\d{2}\b", copyright_evidence)]
    current_year = datetime.now().year
    if (cue_answers.get("outdated_copyright_footer_visual") == "yes"
            and not any(0 < year <= current_year - 2 for year in copyright_year_matches)):
        raise ValueError("NVIDIA NIM marked an outdated screenshot copyright yes without citing an exact year at least three years old.")
    justification = str(parsed.get("design_freshness_justification") or "").strip()
    factor_severities, desktop_severity, mobile_severity = cue_factor_severities(cue_answers)
    desktop_ids = [cue_id for cue_id, _ in CUE_QUESTIONS["design_freshness_desktop"]]
    mobile_ids = [cue_id for cue_id, _ in CUE_QUESTIONS["design_freshness_mobile"]]
    desktop_yes = sum(cue_answers[cue_id] == "yes" for cue_id in desktop_ids)
    mobile_yes = sum(cue_answers[cue_id] == "yes" for cue_id in mobile_ids)
    freshness_not_visible = any(cue_answers[cue_id] == "not_visible" for cue_id in freshness_cue_ids)
    if ((desktop_yes or mobile_yes) and factor_severities["design_freshness"] == "none"
            and not justification and not freshness_not_visible):
        raise ValueError("NVIDIA NIM saw dated cues but rated freshness none with no justification.")
    project_timing = parsed.get("project_timing") or {}
    overflow = parsed.get("mobile_overflow") or {}
    if (project_timing.get("top_examples") not in {"none", "one", "multiple", "unclear"}
            or project_timing.get("mid_new_gallery") not in {"yes", "no", "unclear"}
            or project_timing.get("substantial_content_precedes") not in {"yes", "no", "unclear"}
            or not str(project_timing.get("evidence") or "").strip()):
        raise ValueError("NVIDIA NIM omitted valid project_timing evidence.")
    if (overflow.get("choice") not in {"yes", "no", "unclear"}
            or (overflow.get("choice") == "yes" and not str(overflow.get("evidence") or "").strip())):
        raise ValueError("NVIDIA NIM omitted mobile_overflow evidence.")
    for cue_id in ("image_text_obstruction", "large_blank_section_gap"):
        if cue_answers[cue_id] == "yes" and not str(cue_evidence.get(cue_id) or "").strip():
            raise ValueError(f"NVIDIA NIM marked {cue_id} yes without screenshot evidence.")
    calibration_cues = {
        "project_timing": project_timing,
        "mobile_overflow": overflow,
        "image_text_obstruction": {"choice": cue_answers["image_text_obstruction"],
                                   "evidence": str(cue_evidence.get("image_text_obstruction") or "")},
        "large_blank_section_gap": {"choice": cue_answers["large_blank_section_gap"],
                                    "evidence": str(cue_evidence.get("large_blank_section_gap") or "")},
    }
    factor_cues = {
        "hero_imagery": [cue_id for cue_id, _ in CUE_QUESTIONS["hero_imagery"]],
        "image_quality": [cue_id for cue_id, _ in CUE_QUESTIONS["image_quality"]],
        "design_freshness": freshness_cue_ids,
        "readability": [cue_id for cue_id, _ in CUE_QUESTIONS["readability"]],
        "layout_mobile": [cue_id for cue_id, _ in CUE_QUESTIONS["layout_mobile"]],
    }
    answers = {}
    for factor in VISUAL_FACTORS:
        factor_cue_ids = factor_cues.get(factor, [])
        positive_cues = [cue_id for cue_id in factor_cue_ids
                         if cue_answers.get(cue_id) == "yes"]
        evidence_notes = [str(cue_evidence.get(cue_id) or "").strip()
                          for cue_id in factor_cue_ids
                          if cue_answers.get(cue_id) == "yes" and str(cue_evidence.get(cue_id) or "").strip()]
        unseen_cues = [cue_id for cue_id in factor_cue_ids if cue_answers.get(cue_id) == "not_visible"]
        factor_evidence = "; ".join(evidence_notes[:4])
        if unseen_cues and not evidence_notes:
            if positive_cues:
                factor_evidence = "Positive cue evidence was incomplete; not visible in these captures: " + ", ".join(unseen_cues[:6])
            else:
                factor_evidence = "No positive cue was identified in the visible areas; not visible in these captures: " + ", ".join(unseen_cues[:6])
        elif factor == "design_freshness":
            factor_evidence = design_freshness_evidence(
                cue_answers, cue_evidence, freshness_cue_ids, justification
            )
        elif not factor_evidence:
            factor_evidence = f"No positive {factor.replace('_', ' ')} cue was identified in the supplied views."
        elif unseen_cues:
            factor_evidence += "; additional cues not visible in these captures: " + ", ".join(unseen_cues[:6])
        factor_choice = ("uncertain" if unseen_cues and not positive_cues
                         and all(cue_answers.get(cue_id) == "not_visible" for cue_id in factor_cue_ids)
                         else factor_severities[factor])
        answers[factor] = {
            # Individual NOT_VISIBLE answers remain in cue_answers and in this
            # evidence. They should not make the whole factor unscorable when
            # other cues in that factor were visible and explicitly answered NO.
            # Keep the factor uncertain only when none of its cues were visible.
            "choice": factor_choice,
            "confidence": None,
            "probabilities": {},
            "evidence": (f"Cue-based assessment: {factor_choice}. {factor_evidence}")[:2000],
        }
    return {
        "model": payload.get("model") or body["model"],
        "usage": payload.get("usage") or {},
        "answers": answers,
        "calibration_cues": calibration_cues,
        "cue_answers": cue_answers,
        "cue_evidence": cue_evidence,
        "design_freshness_justification": justification,
        "factor_severities": factor_severities,
        "desktop_freshness": desktop_severity,
        "mobile_freshness": mobile_severity,
    }


def parse_json_object(response_text: str, predicate) -> dict:
    decoder = json.JSONDecoder()
    for index, character in enumerate(response_text):
        if character != "{":
            continue
        try:
            candidate, _ = decoder.raw_decode(response_text, index)
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict) and predicate(candidate):
            return candidate
    raise ValueError("NVIDIA NIM response did not contain the expected JSON object.")


def validate_calibration_cues(parsed: dict) -> dict:
    cues = {}
    for cue in ("project_timing", "mobile_overflow", "image_text_obstruction", "large_blank_section_gap"):
        item = parsed.get(cue)
        if not isinstance(item, dict) or not str(item.get("evidence") or "").strip():
            raise ValueError(f"NVIDIA NIM omitted {cue} evidence.")
        if cue == "project_timing":
            valid = {"top_examples": {"none", "one", "multiple", "unclear"},
                     "mid_new_gallery": {"yes", "no", "unclear"},
                     "substantial_content_precedes": {"yes", "no", "unclear"}}
            for key, choices in valid.items():
                if str(item.get(key) or "").casefold() not in choices:
                    raise ValueError(f"NVIDIA NIM returned invalid project_timing.{key}.")
        elif str(item.get("choice") or "").casefold() not in {"yes", "no", "unclear"}:
            raise ValueError(f"NVIDIA NIM returned invalid {cue} choice.")
        cues[cue] = item
    for cue in ("visual_gap_severity", "text_legibility_severity",
                "mobile_compression_severity", "placeholder_severity"):
        item = parsed.get(cue)
        if (not isinstance(item, dict)
                or str(item.get("choice") or "").casefold() not in POINTS
                or not str(item.get("evidence") or "").strip()):
            raise ValueError(f"NVIDIA NIM omitted valid {cue} evidence.")
        cues[cue] = item
    for cue in ("visual_palette_overload", "sticky_navigation_overlap", "service_card_density",
                "dated_service_icon_grid"):
        item = parsed.get(cue)
        if (not isinstance(item, dict)
                or str(item.get("choice") or "").casefold() not in {"yes", "no", "unclear"}
                or (str(item.get("choice") or "").casefold() == "yes"
                    and not str(item.get("evidence") or "").strip())):
            raise ValueError(f"NVIDIA NIM omitted valid {cue} evidence.")
        cues[cue] = item
    return cues


def combine_usage(primary: dict, supplemental: dict) -> dict:
    keys = set(primary) | set(supplemental)
    combined = {}
    for key in keys:
        left, right = primary.get(key), supplemental.get(key)
        if isinstance(left, (int, float)) and not isinstance(left, bool):
            combined[key] = left + (right if isinstance(right, (int, float)) and not isinstance(right, bool) else 0)
        elif left is not None:
            combined[key] = left
        elif right is not None:
            combined[key] = right
    return combined


def request_nim_calibration_cues(api_key: str, state: dict, assets: dict) -> tuple[dict, dict]:
    screen_names = tuple(state.get("screenshots", {})) or SCREEN_NAMES
    screen_list = ", ".join(screen_names)
    mobile_views = ", ".join(name for name in screen_names if name.startswith("mobile_"))
    prompt = (
        f"Answer these visual observations using only the attached screenshots: {screen_list}. "
        "Do not browse, infer unseen content, or use any human labels. Mid-view source positions are "
        f"{state.get('page_flow_context')}.\n"
        "project_timing.top_examples: none|one|multiple|unclear for distinct supporting project photos in the top views; "
        "do not count a hero or before/after slider. mid_new_gallery: yes|no|unclear if mid views show new project photos. "
        "substantial_content_precedes: yes|no|unclear if meaningful text/location/form comes before those photos. Cite evidence.\n"
        f"mobile_overflow: inspect {mobile_views or 'the mobile screenshots'}; yes only if key content is cut off at a mobile left/right edge; vertical continuation is no. Cite evidence.\n"
        "image_text_obstruction: yes only when the same photographic hero carries BOTH a headline plus at least three separate claim/benefit lines AND a separate inquiry form panel with visible text-entry fields, so the combination covers meaningful parts of the photo. Cite the copy, fields, and obscured area. A normal headline, brief sentence, and ordinary CTA buttons are no; buttons are not form fields.\n"
        "large_blank_section_gap: yes only when a visible project/gallery heading is followed by no project photo and a mostly empty "
        "region occupying more than half the remaining mid screenshot. Cite heading and view.\n"
        "visual_gap_severity: none|minor|moderate|severe for repeated unusually large empty intervals between page sections "
        "that visibly disrupt the content flow; normal spacing is none. Severe means multiple large gaps make the page feel broken or difficult to follow.\n"
        "text_legibility_severity: none|minor|moderate|severe for visible small, low-contrast, or densely packed text. Inspect desktop_bottom_text_detail and mobile_bottom_text_detail at enlarged size before choosing none. Judge each letter against the background directly behind it: black/dark text crossing a dark navy/black illustration remains low contrast even when adjacent sky/background is light. Cite exact text, view, and background; if present on both detail crops, cite both names. Severe means not practically readable.\n"
        "mobile_compression_severity: none|minor|moderate|severe when mobile content is squeezed into a narrow strip or important content "
        "is clipped/crowded; severe means the layout materially prevents reading or use. Do not use document-width measurements. Cite visible evidence.\n"
        "placeholder_severity: none|minor|moderate|severe for visible blank logos, image placeholders, or empty service cards in any supplied view that interrupt "
        "the composition; include service cards with conspicuously large blank areas or sparse content that feel incomplete, but do not count ordinary whitespace or well-filled cards. Severe means pervasive placeholders dominate multiple sections. Cite evidence.\n"
        "visual_palette_overload: yes|no|unclear. Look across desktop_mid, desktop_lower, mobile_mid, mobile_lower, and desktop_scroll. Is near-black used as the background for most of the visible page, with fluorescent/neon lime used repeatedly for large bands, card panels, outlines, and major buttons? Say yes when black and electric lime form the dominant repeated pairing, not only one small accent. Cite the large background/green regions and buttons.\n"
        "sticky_navigation_overlap: yes|no|unclear. Inspect the four ordered panels inside desktop_scroll_sequence and mobile_scroll_sequence; each panel is labeled desktop_scroll_1..4 or mobile_scroll_1..4. Compare navigation position and visible links between successive panels. Answer yes if the nav jumps, duplicates, disappears, clips key links, or crosses/blocks content during the staged scroll. A stable sticky header that ends above the next content is no. Cite at least two exact panel labels and the visible change.\n"
        "service_card_density: yes|no|unclear. Inspect repeated service/benefit cards as a group. Say yes when at least three adjacent cards each use a decorative illustration about half the card's width and one-quarter of its height above centered text/buttons, and the repeated oversized art plus large surrounding gaps makes the whole row feel bulky or incomplete. This can be yes even when each card has several lines of copy and a button. Say no for compact icons, photo cards, or normally proportioned content. Cite the grid and view.\n"
        "dated_service_icon_grid: yes|no|unclear. Do three or more service/feature cards repeat large illustrative 3D or emoji-like icons with centered text and buttons, making the grid feel template-like or dated? Answer yes only if the oversized generic illustrations dominate the cards; do not count compact flat icons or polished photography cards. Cite the card grid and views.\n"
        "Return one JSON object only, with this exact shape and no additional prose: "
        '{"project_timing":{"top_examples":"none|one|multiple|unclear","mid_new_gallery":"yes|no|unclear",'
        '"substantial_content_precedes":"yes|no|unclear","evidence":"..."},'
        '"mobile_overflow":{"choice":"yes|no|unclear","evidence":"..."},'
        '"image_text_obstruction":{"choice":"yes|no|unclear","evidence":"..."},'
        '"large_blank_section_gap":{"choice":"yes|no|unclear","evidence":"..."},'
        '"visual_gap_severity":{"choice":"none|minor|moderate|severe","evidence":"..."},'
        '"text_legibility_severity":{"choice":"none|minor|moderate|severe","evidence":"..."},'
        '"mobile_compression_severity":{"choice":"none|minor|moderate|severe","evidence":"..."},'
        '"placeholder_severity":{"choice":"none|minor|moderate|severe","evidence":"..."},'
        '"visual_palette_overload":{"choice":"yes|no|unclear","evidence":"..."},'
        '"sticky_navigation_overlap":{"choice":"yes|no|unclear","evidence":"..."},'
        '"service_card_density":{"choice":"yes|no|unclear","evidence":"..."},'
        '"dated_service_icon_grid":{"choice":"yes|no|unclear","evidence":"..."}}'
    )
    content = [{"type": "text", "text": prompt}]
    for name in screen_names:
        ref = state["screenshots"][name]
        content.append({"type": "text", "text": f"Screenshot: {name}"})
        content.append({"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + assets[ref]["data_base64"]
        }})
    body = {"model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.0, "top_p": 1.0, "max_tokens": 1800,
            "stream": False, "chat_template_kwargs": {"enable_thinking": False}}
    request = Request(API_URL, data=json.dumps(body).encode("utf-8"), headers={
        "Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
        "Accept": "application/json",
    }, method="POST")
    try:
        with urlopen(request, timeout=180) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"NVIDIA NIM calibration-cue follow-up returned HTTP {exc.code}; response body suppressed.") from None
    except URLError as exc:
        raise RuntimeError(f"NVIDIA NIM calibration-cue follow-up failed ({type(exc.reason).__name__}).") from None
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not choices:
        raise ValueError("NVIDIA NIM calibration-cue follow-up returned no completion.")
    text = (choices[0].get("message") or {}).get("content") or ""
    if isinstance(text, list):
        text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
    if not isinstance(text, str):
        raise ValueError("NVIDIA NIM calibration-cue follow-up returned an invalid response body.")
    parsed = parse_json_object(text, lambda obj: "project_timing" in obj)
    return validate_calibration_cues(parsed), payload.get("usage") or {}


def request_nim_service_card_density(api_key: str, state: dict, assets: dict) -> tuple[dict, dict]:
    """Ask one focused, screenshot-only question about bulky repeated feature cards."""
    screen_names = tuple(state.get("screenshots", {})) or SCREEN_NAMES
    prompt = (
        f"Use only these supplied screenshots: {', '.join(screen_names)}. Do not browse or use human labels. "
        "Inspect visible service, feature, or benefit card grids. Return JSON only with this exact shape: "
        '{"choice":"yes|no|unclear","evidence":"..."}. '
        "Answer yes only when at least three adjacent cards repeat large colorful decorative illustrations "
        "that occupy roughly 40% or more of each card's width, above centered heading, paragraph, and button, "
        "and generous gaps/padding make the cards look disproportionately tall or visually bulky. "
        "The icons may be trophy, phone, award-seal, or similar illustrations; evaluate their size and the repeated card composition, "
        "even if the cards contain copy and buttons. Answer no for compact flat icons, photo cards, or normally proportioned cards. "
        "If the supplied views do not show enough of a repeated grid, answer unclear. Cite the screenshot, number of cards, "
        "illustration size relative to card width, and spacing that supports your answer."
    )
    content = [{"type": "text", "text": prompt}]
    for name in screen_names:
        ref = state["screenshots"][name]
        content.append({"type": "text", "text": f"Screenshot: {name}"})
        content.append({"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + assets[ref]["data_base64"]
        }})
    body = {"model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.0, "top_p": 1.0, "max_tokens": 300,
            "stream": False, "chat_template_kwargs": {"enable_thinking": False}}
    request = Request(API_URL, data=json.dumps(body).encode("utf-8"), headers={
        "Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
        "Accept": "application/json",
    }, method="POST")
    try:
        with urlopen(request, timeout=180) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"NVIDIA NIM focused card-cue request returned HTTP {exc.code}; response body suppressed.") from None
    except URLError as exc:
        raise RuntimeError(f"NVIDIA NIM focused card-cue request failed ({type(exc.reason).__name__}).") from None
    choices = payload.get("choices") if isinstance(payload, dict) else None
    if not choices:
        raise ValueError("NVIDIA NIM focused card-cue request returned no completion.")
    response_text = (choices[0].get("message") or {}).get("content") or ""
    if isinstance(response_text, list):
        response_text = "".join(part.get("text", "") for part in response_text if isinstance(part, dict))
    parsed = parse_json_object(response_text, lambda obj: "choice" in obj and "evidence" in obj)
    choice = str(parsed.get("choice") or "").casefold()
    if choice not in {"yes", "no", "unclear"}:
        raise ValueError("NVIDIA NIM focused card-cue request returned an invalid choice.")
    if choice == "yes" and not str(parsed.get("evidence") or "").strip():
        raise ValueError("NVIDIA NIM focused card-cue request omitted evidence.")
    return {"choice": choice, "evidence": str(parsed.get("evidence") or "")}, payload.get("usage") or {}


def evaluate(record: dict, screenshot_dir: Path, api_key: str, replicate_count: int = 3,
             audit_factor_assessments: dict | None = None, page_flow_context: str = "not available",
             diagnostics_dir: Path | None = None) -> dict:
    current_year = datetime.now().year
    refs, assets = {}, {}
    prepared_bytes = 0
    for name in SCREEN_NAMES:
        path = screenshot_dir / f"{name}.jpg"
        if not path.is_file():
            raise FileNotFoundError(f"Required NIM screenshot is missing: {name}.jpg")
        # The API rejects images above 1568px on either axis and caps the
        # expanded request at 32 MiB. Re-export consistently as baseline JPEG.
        with Image.open(path) as original:
            image = ImageOps.exif_transpose(original).convert("RGB")
            image.thumbnail((1568, 1568), Image.Resampling.LANCZOS)
            buffer = BytesIO()
            image.save(buffer, format="JPEG", quality=86, optimize=True, progressive=False)
            image_bytes = buffer.getvalue()
        prepared_bytes += len(image_bytes)
        ref = f"nim-{uuid.uuid4()}"
        refs[name] = ref
        assets[ref] = {"type": "image", "format": "jpg", "data_base64": base64.b64encode(image_bytes).decode("ascii")}
    if prepared_bytes * 4 // 3 > 30 * 1024 * 1024:
        raise ValueError("Prepared NIM screenshots exceed the safe request-size budget.")
    state = {
        "business": record.get("business_name"),
        "website": record.get("final_url") or record.get("canonical_url"),
        "screenshots": refs,
        "instruction": f"Judge visual design only from these supplied screenshots: {', '.join(SCREEN_NAMES)}. Do not browse or infer unseen content. Use the explicitly supplied responsive-navigation geometry audit as source-backed evidence for that cue.",
        "page_flow_context": page_flow_context,
        "responsive_navigation_audit": (record.get("site_checks") or {}).get("responsive_navigation_audit") or
                                       ((record.get("evidence") or {}).get("site_checks") or {}).get("responsive_navigation_audit") or {},
    }
    audit = script_audit_summary(record)
    results, scores = [], []
    for replicate in range(1, replicate_count + 1):
        response = None
        last_error = None
        for attempt in range(4):
            try:
                response = request_nim(api_key, state, assets)
                break
            except Exception as exc:
                last_error = exc
                message = str(exc).lower()
                retryable = (
                    isinstance(exc, (ConnectionError, TimeoutError, URLError))
                    or (isinstance(exc, RuntimeError) and (
                        "connection" in message
                        or any(f"http {code}" in message for code in (429, 500, 502, 503, 504))))
                    or (isinstance(exc, ValueError) and any(token in message for token in (
                        "omitted cue", "omitted evidence", "invalid json", "invalid project_timing",
                        "omitted mobile_overflow", "invalid ",
                    )))
                )
                if not retryable or attempt == 3:
                    raise
                retry_after = 0
                if "retry-after=" in message:
                    try:
                        retry_after = int(message.split("retry-after=", 1)[1].split(";", 1)[0])
                    except ValueError:
                        retry_after = 0
                delay = max(retry_after, min(8 * (2 ** attempt), 32))
                time.sleep(delay)
        if response is None:
            raise last_error or RuntimeError("NVIDIA NIM did not produce a cue assessment.")
        cue_answers = response.get("cue_answers") or {}
        cue_evidence = response.get("cue_evidence") or {}
        answers = response.get("answers") or {}
        factors = {}
        for factor in VISUAL_FACTORS:
            answer = answers.get(factor) or {}
            severity = answer.get("choice")
            if severity not in POINTS and severity != "uncertain":
                raise ValueError(f"NIM returned no recognized {factor} severity.")
            factors[factor] = {
                "state": "uncertain" if severity == "uncertain" else "assessed",
                "severity": None if severity == "uncertain" else severity,
                "source": "screenshots",
                "evidence": (f"{answer['evidence']} NIM selected {severity}; "
                             f"confidence={answer.get('confidence')}."),
            }
        inherited_audit = audit_factor_assessments or {}
        if isinstance(inherited_audit.get("broken_images"), dict) and isinstance(inherited_audit.get("interactions"), dict):
            factors["broken_images"] = inherited_audit["broken_images"]
            factors["interactions"] = inherited_audit["interactions"]
        else:
            images = audit.get("broken_images") or {}
            image_classification = classify_broken_image_audit(images)
            failed_images = image_classification["confirmed_failed_image_count"]
            if failed_images:
                severity = broken_image_severity(images, failed_images)
                factors["broken_images"] = {"state": "assessed", "severity": severity,
                    "source": "script_audit",
                    "evidence": (f"The source-backed audit confirmed {failed_images} visible customer-facing image(s) failed to load; "
                                 "broken content images materially damage page presentation and trust.")}
            elif image_classification.get("status") in {"clear", "sampled"}:
                factors["broken_images"] = {"state": "assessed", "severity": "none",
                    "source": "script_audit", "evidence": "The existing script audit found no confirmed broken images."}
            elif images.get("screenshot_fallback_allowed"):
                factors["broken_images"] = {"state": "uncertain", "severity": None,
                    "source": "screenshots_and_script_audit",
                    "evidence": "The automated image audit was inconclusive and visible screenshot evidence was not independently classified; broken-image status is uncertain."}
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
                severity = ("none" if not issue_count else "minor" if issue_count == 1
                            else "moderate" if issue_count <= 3 else "severe")
                evidence = ("The completed script audit found no failed tested controls, broken internal links, or broken same-page anchors."
                            if not issue_count else
                            f"The completed script audit found {len(failed_controls)} failed interaction control(s), {len(broken_links)} broken internal link(s), and {len(broken_anchors)} broken same-page anchor(s).")
                factors["interactions"] = {"state": "assessed", "severity": severity,
                    "source": "script_audit", "evidence": evidence}
            else:
                factors["interactions"] = {"state": "uncertain", "severity": None,
                    "source": "script_audit", "evidence": "The existing interaction audit was incomplete."}
        replicate_audit = dict(audit)
        script_footer = (audit.get("copyright_footer_signal") or {})
        visual_footer_year = None
        if cue_answers.get("outdated_copyright_footer_visual") == "yes":
            cited_years = [int(value) for value in re.findall(
                r"\b(?:19|20)\d{2}\b", str(cue_evidence.get("outdated_copyright_footer_visual") or "")
            )]
            visual_footer_year = next((year for year in cited_years if year <= current_year - 3), None)
        if visual_footer_year is not None:
            merged_years = sorted(set(
                year for year in (script_footer.get("displayed_years") or [])
                if isinstance(year, int) and not isinstance(year, bool)
            ) | {visual_footer_year})
            replicate_audit["copyright_footer_signal"] = {
                **script_footer,
                "status": "screenshot_confirmed" if script_footer.get("status") in {None, "not_run"} else script_footer.get("status"),
                "current_year": int(script_footer.get("current_year") or current_year),
                "displayed_years": merged_years,
                "older_years": sorted(year for year in merged_years if current_year - year > 2),
                "visual_evidence": str(cue_evidence.get("outdated_copyright_footer_visual") or ""),
            }
        apply_mobile_content_overflow_evidence(factors, replicate_audit)
        scored = normalize_and_score(factors, replicate_audit)
        diagnostic = {
            "replicate": replicate,
            "model": response.get("model"),
            "usage": response.get("usage"),
            "answers": answers,
            "cue_answers": response.get("cue_answers"),
            "cue_evidence": response.get("cue_evidence"),
            "design_freshness_justification": response.get("design_freshness_justification"),
            "factors": factors,
            "scoring": scored,
        }
        if diagnostics_dir is not None:
            diagnostics_dir.mkdir(parents=True, exist_ok=True)
            diagnostic_path = diagnostics_dir / f"replicate-{replicate}.json"
            diagnostic_path.write_text(json.dumps(diagnostic, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")
        if scored.get("errors") or scored.get("score") is None:
            details = {
                "errors": scored.get("errors") or [],
                "uncertain_factors": scored.get("uncertain_factors") or [],
            }
            raise ValueError("NIM scorecard is incomplete or uncertain; "
                             f"replicate {replicate}: {json.dumps(details, ensure_ascii=False)}. "
                             "No fallback to ChatGPT is applied.")
        scores.append(scored["score"])
        results.append({"replicate": replicate, "model": response.get("model"),
                        "usage": response.get("usage"), "answers": answers,
                        "cue_answers": response.get("cue_answers"),
                        "cue_evidence": response.get("cue_evidence"),
                        "design_freshness_justification": response.get("design_freshness_justification"),
                        "calibration_cues": response.get("calibration_cues"),
                        "scoring": scored})
    supplemental_cues = None
    supplemental_usage = {}
    last_supplemental_error = None
    for attempt in range(4):
        try:
            supplemental_cues, supplemental_usage = request_nim_calibration_cues(api_key, state, assets)
            break
        except Exception as exc:
            last_supplemental_error = exc
            message = str(exc).lower()
            retryable = (
                isinstance(exc, (ConnectionError, TimeoutError, URLError))
                or (isinstance(exc, RuntimeError) and (
                    "connection" in message
                    or any(f"http {code}" in message for code in (429, 500, 502, 503, 504))))
                or (isinstance(exc, ValueError) and "omitted" in message)
            )
            if not retryable or attempt == 3:
                raise
            time.sleep(min(8 * (2 ** attempt), 32))
    if supplemental_cues is None:
        raise last_supplemental_error or RuntimeError("NVIDIA NIM did not produce supplemental visual cues.")
    focused_card_replicates, focused_card_usage_parts = [], []
    for replicate in range(1, 4):
        cue = usage = None
        last_card_error = None
        for attempt in range(4):
            try:
                cue, usage = request_nim_service_card_density(api_key, state, assets)
                break
            except Exception as exc:
                last_card_error = exc
                message = str(exc).casefold()
                retryable = (
                    isinstance(exc, (ConnectionError, TimeoutError, URLError))
                    or (isinstance(exc, RuntimeError) and (
                        "connection" in message
                        or any(f"http {code}" in message for code in (429, 500, 502, 503, 504))))
                    or (isinstance(exc, ValueError) and "invalid" in message)
                )
                if not retryable or attempt == 3:
                    raise
                time.sleep(min(8 * (2 ** attempt), 32))
        if cue is None:
            raise last_card_error or RuntimeError("NVIDIA NIM did not produce focused card-density evidence.")
        focused_card_replicates.append({"replicate": replicate, **cue, "usage": usage})
        focused_card_usage_parts.append(usage or {})
    focused_yes = sum(item["choice"] == "yes" for item in focused_card_replicates)
    focused_no = sum(item["choice"] == "no" for item in focused_card_replicates)
    focused_choice = "yes" if focused_yes >= 2 else "no" if focused_no >= 2 else "unclear"
    focused_evidence = " ".join(
        item["evidence"] for item in focused_card_replicates if item["choice"] == focused_choice)
    supplemental_cues["service_card_density"] = {
        "choice": focused_choice,
        "evidence": f"Focused 3-replicate majority: {focused_yes} yes, {focused_no} no. {focused_evidence}".strip(),
    }
    focused_usage = {
        key: sum(part.get(key, 0) for part in focused_card_usage_parts if isinstance(part.get(key), (int, float)))
        for key in {key for part in focused_card_usage_parts for key in part
                    if isinstance(part.get(key), (int, float))}
    }
    supplemental_usage = combine_usage(supplemental_usage, focused_usage)
    aggregate_reviews = []
    for item in results:
        scoring = item["scoring"]
        aggregate_reviews.append({
            "provider": "NIM",
            "visual_opportunity_score": scoring["score"],
            "scorecard_validation_status": "valid",
            "factor_assessments": scoring.get("factors") or {},
            "score_calibration": {"factor_points": {
                key: {"points": value}
                for key, value in (scoring.get("factor_points") or {}).items()
            }, "score_contributions": scoring.get("score_contributions", []),
                "stale_copyright_points": scoring.get("stale_copyright_points", 0),
                "dated_style_corroboration_points": scoring.get("dated_style_corroboration_points", 0),
                "http_only_transport_status": scoring.get("http_only_transport_status", "unknown"),
                "http_only_points": scoring.get("http_only_points", 0)},
        })
    aggregation = choose_aggregate_score(aggregate_reviews)
    mean = aggregation["mean"]
    score = aggregation["score"]
    verdict = "pass" if score < 50 else "medium" if score < 75 else "high"
    return {
        "provider": "NIM", "model": results[-1].get("model"),
        "status": "passed", "replicates_required": replicate_count,
        "replicates_completed": len(results), "replicate_scores": scores,
        "mean_score": mean, "score": score, "verdict": verdict,
        "replicate_aggregation": aggregation["method"],
        "pervasive_dated_identity": aggregation.get("pervasive_dated_identity"),
        "pervasive_dated_identity_floor_applied": aggregation.get(
            "pervasive_dated_identity_floor_applied", False
        ),
        "score_before_pervasive_dated_identity_floor": aggregation.get(
            "score_before_pervasive_dated_identity_floor", score
        ),
        "disagreement": aggregation,
        "replicates": results, "supplemental_calibration_cues": supplemental_cues,
        "focused_service_card_density_replicates": focused_card_replicates,
        "supplemental_calibration_usage": supplemental_usage,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--screenshot-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    key = os.environ.get("NVIDIA_NIM_API_KEY", "").strip()
    if not key:
        parser.error("NVIDIA_NIM_API_KEY secret is required when NIM assessment is enabled.")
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
