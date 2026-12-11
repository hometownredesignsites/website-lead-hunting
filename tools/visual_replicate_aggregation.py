"""Shared replicate aggregation rules for durable scorecards and live ledgers."""
from __future__ import annotations

import statistics
import re
from typing import Any


DISAGREEMENT_THRESHOLD_POINTS = 30

_DESIGN_CUE_GROUPS = {
    "typography": ("serif", "sans-serif", "typeface", "typography", "font", "oversized"),
    "panels": ("panel", "boxed", "black content", "heavy background", "framed"),
    "controls": ("button", "rectangular control", "boxy control", "navigation control", "small controls", "small buttons", "small navigation"),
    "ornamentation": ("gold accent", "gradient", "border", "shadow", "texture", "ornament"),
    "layout": ("spacing", "hierarchy", "layout", "grid", "clutter", "density", "fixed-width", "fixed width", "narrow column", "unused margin", "unused margins", "unused gutter", "empty margin", "empty margins", "broad margins", "unused space", "viewport use"),
    "readability": ("low contrast", "small text", "dense copy", "dense text", "dense content", "long paragraphs", "scanability", "legibility"),
    "imagery": ("low-resolution", "low resolution", "dated graphics", "pixelated", "poor crop", "stretched image", "image quality"),
}
_DESIGN_AREAS = (
    "hero", "desktop_top", "mobile_top", "gallery", "portfolio", "contact",
    "navigation", "footer", "service section", "desktop_mid", "mobile_mid",
    "main content", "content column", "sidebar", "header", "page body",
)
_FACTOR_CUES = {
    "hero_imagery": ("hero", "first viewport", "top screenshot", "prominent image", "video", "photograph"),
    "image_quality": ("blur", "pixelat", "resolution", "crop", "stretched", "sharp", "clear", "image"),
    "readability": ("contrast", "legible", "readable", "text", "font size"),
    "layout_mobile": ("mobile", "clipping", "overlap", "overflow", "viewport", "layout", "navigation"),
    "broken_images": ("broken image", "failed image", "image request", "screenshot", "source"),
    "interactions": ("anchor", "link", "button", "menu", "control", "interaction", "tab", "form"),
}
_SCREENSHOT_REFERENCES = (
    "desktop_top", "desktop_mid", "mobile_top", "mobile_mid", "hero", "gallery",
    "portfolio", "contact", "navigation", "footer", "first viewport", "mobile view",
)
_GENERIC_ONLY = (
    "looks dated", "feels dated", "looks old", "feels old", "dated design",
    "outdated design", "not modern", "poor design",
)
_DATEDNESS_MARKERS = ("dated", "outdated", "old-fashioned", "old fashioned", "visibly old")

# A dated identity floor requires distinct visual pattern families, not several
# synonyms for one detail. The inventory is intentionally separate from the
# factor-point taxonomy: it is a cross-replicate confirmation cue.
_DATED_VISUAL_PATTERN_FAMILIES = {
    "gradient_gloss_3d": ("gradient", "gloss", "bevel", "emboss", "3d effect", "3d styling",
                          "3d/cartoon", "3d lettering", "raised 3d", "raised lettering", "dimensional 3d"),
    "dated_branding_graphics": ("dated logo", "older logo", "old logo", "illustrated logo",
                                "dated graphics", "outdated graphics", "clip-art", "clipart",
                                "dated stick-figure", "stick-figure logo", "musician graphics",
                                "decorative header graphics"),
    "legacy_color_blocking": ("bright yellow", "orange navigation", "legacy palette",
                              "saturated color blocking", "saturated palette", "clashing colors",
                              "high-contrast color blocks", "loud color blocks"),
    "traditional_typography": ("traditional/decorative typography", "traditional/decorative display lettering",
                               "decorative display lettering", "traditional serif", "serif-heavy",
                               "serif heading typography", "serif typography", "traditional typography",
                               "old-fashioned typography", "dated typography", "decorative typography"),
    "dated_navigation_controls": ("dated navigation", "outdated navigation", "old-fashioned navigation",
                                  "legacy-style navigation", "traditional navigation", "small traditional navigation",
                                  "compact legacy-style navigation", "navigation styling", "outdated controls",
                                  "dated controls", "beveled controls", "heavily styled navigation"),
    "dated_dividers_gallery": ("dated dividers/gallery styling", "dotted divider", "dotted column",
                               "dated gallery", "framed gallery", "bordered gallery",
                               "ornamental divider", "dated borders"),
    "rigid_legacy_layout": ("fixed-width", "fixed width", "rigid columns", "outdated multi-column",
                            "rigid/legacy layout", "old-fashioned structure", "boxed layout"),
}
_DATED_VISUAL_AREAS = {
    "header_navigation": ("header/navigation", "header", "masthead", "navigation", "logo", "desktop_top", "mobile_top"),
    "hero": ("hero", "banner"),
    "main_content": ("main content", "page body", "desktop_mid", "mobile_mid", "content presentation"),
    "gallery_portfolio": ("gallery/portfolio", "gallery", "portfolio", "project gallery"),
    "services": ("services", "service section", "service cards"),
    "footer_contact": ("footer/contact", "footer", "contact section"),
}


def _dated_inventory_section(text: str, label: str) -> str | None:
    match = re.search(
        rf"\b{re.escape(label)}\s*:\s*(.*?)(?=\s*;\s*(?:major areas|source\s*=)|$)",
        text, flags=re.IGNORECASE | re.DOTALL,
    )
    return match.group(1).strip(" []\t\r\n") if match else None


def _dated_identity_evidence(review: dict[str, Any]) -> dict[str, Any]:
    factors = review.get("factor_assessments") or review.get("factors") or {}
    factor = factors.get("design_freshness") or {}
    evidence = str(factor.get("evidence") or "")
    normalized = " ".join(evidence.casefold().split())
    patterns_section = _dated_inventory_section(evidence, "dated patterns")
    areas_section = _dated_inventory_section(evidence, "major areas")
    pattern_source = patterns_section if patterns_section is not None else normalized
    area_source = areas_section if areas_section is not None else normalized
    patterns = sorted(
        family for family, aliases in _DATED_VISUAL_PATTERN_FAMILIES.items()
        if any(alias in pattern_source for alias in aliases)
    )
    if areas_section is not None:
        areas = sorted(
            area for area, aliases in _DATED_VISUAL_AREAS.items()
            if any(alias in area_source for alias in aliases)
        )
    else:
        areas = sorted(
            area for area, aliases in _DATED_VISUAL_AREAS.items()
            if any(alias in normalized for alias in aliases
                   if alias not in {"desktop_top", "mobile_top", "desktop_mid", "mobile_mid"})
        )
        # Legacy reviews cite viewport images rather than the newer named-area
        # inventory. A top and a mid capture count as two areas; a screenshot
        # and the section name within that same screenshot do not count twice.
        if len(areas) < 2:
            has_top = any(name in normalized for name in ("desktop_top", "mobile_top"))
            has_mid = any(name in normalized for name in ("desktop_mid", "mobile_mid"))
            if has_top:
                areas.append("above_fold")
            if has_mid:
                areas.append("mid_page")
        areas = sorted(set(areas))
    explicit_inventory = patterns_section is not None and areas_section is not None
    datedness_confirmed = any(marker in normalized for marker in _DATEDNESS_MARKERS)
    qualifies = (
        factor.get("state") == "assessed"
        and len(patterns) >= 3
        and len(areas) >= 2
        and (explicit_inventory or datedness_confirmed)
    )
    return {
        "qualifies": qualifies,
        "distinct_pattern_families": patterns,
        "major_areas": areas,
        "pattern_count": len(patterns),
        "area_count": len(areas),
        "explicit_inventory": explicit_inventory,
    }


def pervasive_dated_identity_summary(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """Require the specified dated-identity evidence in at least two of three reviews."""
    per_replicate = [_dated_identity_evidence(review) for review in reviews]
    qualifying = [index for index, item in enumerate(per_replicate, start=1) if item["qualifies"]]
    applied = len(reviews) == 3 and len(qualifying) >= 2
    return {
        "applied": applied,
        "floor_score": 75,
        "replicates_required": 3,
        "replicate_confirmations_required": 2,
        "pattern_families_required": 3,
        "major_areas_required": 2,
        "qualifying_replicates": qualifying,
        "replicates": per_replicate,
    }


def factor_points_for(review: dict[str, Any]) -> dict[str, int]:
    calibration = review.get("score_calibration") or {}
    factors = calibration.get("factor_points") or {}
    return {
        key: int(value.get("points", 0))
        for key, value in factors.items()
        if isinstance(value, dict) and isinstance(value.get("points", 0), (int, float))
    }


def has_specific_scored_factor_evidence(review: dict[str, Any]) -> bool:
    """Require validated, concrete evidence for at least one scored factor."""
    if review.get("scorecard_validation_status") != "valid":
        return False
    points = factor_points_for(review)
    factors = review.get("factor_assessments") or review.get("factors") or {}
    scored = [key for key, value in points.items() if value > 0]
    if not scored:
        return False

    for key in scored:
        factor = factors.get(key) or {}
        evidence = str(factor.get("evidence") or "").strip()
        normalized = " ".join(evidence.casefold().split())
        if factor.get("state") != "assessed" or len(evidence) < 60:
            continue
        if any(normalized == phrase for phrase in _GENERIC_ONLY):
            continue
        if key == "design_freshness":
            matched_groups = sum(
                any(cue in normalized for cue in cues)
                for cues in _DESIGN_CUE_GROUPS.values()
            )
            matched_areas = sum(area in normalized for area in _DESIGN_AREAS)
            # A high design-freshness score needs more than a taste judgment:
            # multiple observable dated patterns must recur across areas.
            datedness_is_explicit = any(marker in normalized for marker in _DATEDNESS_MARKERS)
            # NIM's calibrated factor contract requires a moderate/severe
            # design-freshness label to be supported by dated cues. Preserve
            # the concrete multi-cue and multi-area checks below while
            # accepting that structured severity as the datedness assertion.
            if str(review.get("provider") or "").casefold() == "nim":
                datedness_is_explicit = datedness_is_explicit or factor.get("severity") in {"moderate", "severe"}
            if not datedness_is_explicit or matched_groups < 2 or matched_areas < 2:
                continue
        else:
            if not any(cue in normalized for cue in _FACTOR_CUES.get(key, ())):
                continue
            if factor.get("source") in {"screenshots", "screenshots_and_script_audit"} and not any(
                area in normalized for area in _SCREENSHOT_REFERENCES
            ):
                continue
        return True
    return False


def choose_aggregate_values(scores: list[int], highest_evidence_supported: bool) -> dict[str, Any]:
    """Use the maximum on large, evidence-backed disagreement; otherwise mean."""
    scores = [int(score) for score in scores]
    exact_mean = statistics.mean(scores)
    rounded_mean = int(exact_mean + 0.5)
    score_range = max(scores) - min(scores)
    trigger = score_range >= DISAGREEMENT_THRESHOLD_POINTS
    highest_index = max(range(len(scores)), key=scores.__getitem__)
    applied = trigger and highest_evidence_supported
    score = scores[highest_index] if applied else rounded_mean
    return {
        "score": score,
        "mean": exact_mean,
        "range": score_range,
        "method": "highest_valid_replicate_on_range_gte_30" if applied else "arithmetic_mean_rounded_half_up",
        "disagreement_triggered": trigger,
        "override_applied": applied,
        "disagreement_review_required": trigger and not highest_evidence_supported,
        "selected_replicate": highest_index + 1 if applied else None,
        "selected_score": scores[highest_index] if applied else None,
        "evidence_supported": highest_evidence_supported,
        "threshold_points": DISAGREEMENT_THRESHOLD_POINTS,
    }


def choose_aggregate_score(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate validated replicate reviews using the shared threshold rule."""
    scores = [int(review["visual_opportunity_score"]) for review in reviews]
    highest_index = max(range(len(scores)), key=scores.__getitem__)
    evidence_supported = has_specific_scored_factor_evidence(reviews[highest_index])
    aggregation = choose_aggregate_values(scores, evidence_supported)
    dated_identity = pervasive_dated_identity_summary(reviews)
    aggregation["pervasive_dated_identity"] = dated_identity
    aggregation["pervasive_dated_identity_floor_applied"] = dated_identity["applied"]
    if dated_identity["applied"]:
        aggregation["score_before_pervasive_dated_identity_floor"] = aggregation["score"]
        aggregation["score"] = max(aggregation["score"], dated_identity["floor_score"])
        aggregation["method"] += "+pervasive_dated_identity_high_floor"
    return aggregation
