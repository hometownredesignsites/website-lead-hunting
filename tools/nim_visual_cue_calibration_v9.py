"""Experimental v9 question set for full-page Lead Finder visual calibration.

This module is kept separate from the parity-tested v6 inventory until the
v9 cohort run passes both the Lead Finder agreement gate and the v6 control.
"""
from __future__ import annotations

from nim_visual_cue_calibration import SEVERITY_ORDER, count_yes, cues_to_severity


CUE_QUESTIONS = {
    "design_freshness_desktop": [
        ("promo_overlay_desktop", 'Is there a hero banner with promotional overlay boxes or discount callouts (e.g., "SAVE BIG", "$X OFF", "Limited time")?'),
        ("small_logo_desktop", "Is the company logo small and non-prominent in the header (not a dominant brand element)?"),
        ("colored_hero_overlay_desktop", "Does the hero section use a colored overlay box (gray, teal, beige) over an image with text on top?"),
        ("fixed_width_desktop", "Does the page use a non-responsive fixed-width container with wide unused side margins on desktop?"),
        ("dated_graphics_desktop", "Are there dated graphics visible — starburst badges, beveled buttons, glossy effects, or ornamental logos?"),
        ("constrained_column_desktop", "Is main content in a narrow constrained column rather than using available desktop viewport width?"),
        ("default_fonts_desktop", "Does typography use default system fonts with no clear heading-to-body hierarchy?"),
        ("dated_type_spacing_desktop", "Across desktop views, do typography hierarchy, spacing, alignment, or component treatments look dated in at least two prominent areas? Name the areas and concrete cues; broad margins or a distinctive palette alone do not count."),
        ("multiple_areas_dated_desktop", "Do dated design cues appear across two or more prominent page areas (header, mid-section, footer)?"),
    ],
    "design_freshness_mobile": [
        ("text_clipped_mobile", "Is text clipped or cut off at the left or right edges of the mobile viewport?"),
        ("promo_overlay_mobile", "Is there a hero banner with promotional overlay boxes or discount callouts on mobile?"),
        ("small_logo_mobile", "Is the company logo small and non-prominent in the mobile header?"),
        ("colored_hero_overlay_mobile", "Does the mobile hero section use a colored overlay box over an image with text on top?"),
        ("fixed_width_mobile", "Does content appear cramped or fixed-width rather than using full mobile viewport width?"),
        ("dated_graphics_mobile", "Are there dated graphics visible on mobile — starburst badges, beveled buttons, glossy effects?"),
        ("small_controls_mobile", "Are buttons/links too small to tap comfortably on mobile?"),
        ("mobile_clipping_mobile", "Is content clipped at left/right edges on mobile?"),
        ("dated_type_spacing_mobile", "Across mobile views, do typography hierarchy, spacing, alignment, or component treatments look dated in at least two prominent areas? Name the areas and concrete cues; broad margins or a distinctive palette alone do not count."),
        ("multiple_areas_dated_mobile", "Do dated design cues appear across two or more prominent page areas on mobile?"),
    ],
    "readability": [
        ("small_body_text", "Are typical body paragraphs, bullet lists, card descriptions, or labels visibly small enough at the shown viewport size to require close reading?"),
        ("low_contrast_text", "Is text low contrast (for example, light gray on white or dark text on a similar dark background) in a way that makes reading harder?"),
        ("dense_paragraphs", "Are there long unbroken paragraphs or repeated dense blocks of copy, bullets, or cards that make scanning difficult, even when the content is broken into sections?"),
        ("recurring_readability_problem", "Across the supplied views, do small, low-contrast, or dense text problems recur in at least two distinct prominent sections and materially slow reading or scanning? Cite both sections; a long page alone is not enough."),
    ],
    "layout_mobile": [
        ("mobile_horizontal_clipping", "Is content clipped at left/right edges on mobile?"),
        ("small_tap_targets", "Are buttons/links too small to tap comfortably on mobile?"),
        ("horizontal_scroll_needed", "Does the page require horizontal scrolling on mobile?"),
        ("severe_mobile_failure", "Does a mobile view show a severe responsive failure, such as the desktop layout squeezed into a narrow strip, or key navigation/content/actions far outside the viewport so normal use is materially impaired? Minor edge clipping alone is no."),
    ],
    "hero_imagery": [
        ("generic_stock_photo", "Is the hero image a generic stock photo unrelated to the specific business?"),
        ("no_hero_image", "Is there no hero image at all in the top viewport?"),
        ("hero_promo_overlay", 'Does the hero section have promotional overlay boxes or discount callouts (e.g. "$X OFF", "SAVE BIG") overlaid on the image?'),
        ("dated_nav_buttons", "Are there dated navigation buttons (beveled, rounded pill-style, glossy) in the header/hero area?"),
        ("image_text_obstruction", "In desktop_top or mobile_top, does the same photographic hero background carry BOTH (a) a dense block with a headline plus several benefit/claim lines and (b) a separate inquiry form or large callout panel on top of the photo, so image details are covered across much of the hero? Answer yes only when both text areas are layered over the photo; one short headline with one button is no. Cite the screenshot and name both overlaid areas."),
    ],
    "page_flow": [
        ("large_blank_section_gap", "Across any supplied desktop or mobile view, is there a major blank interval or obvious empty placeholder module that interrupts page content (for example, an empty striped/content area, a large unused image area, or a project/logo section with conspicuously missing items)? Answer yes only when the blank area is large enough to disrupt continuity or scanning, not for ordinary spacing or a crop ending. Cite the exact lower/top/mid view and visible section."),
    ],
    "image_quality": [
        ("blurry_images", "Are visible images blurry or out of focus?"),
        ("blank_logo_content_placeholders", "Do prominent logo or content grids contain conspicuous empty placeholder slots among populated items, interrupting an otherwise polished section? Cite the view and section."),
    ],
    "interactions": [("non_functional_buttons", "Do buttons appear non-functional or broken?")],
}


def freshness_severity(cue_answers: dict) -> tuple[str, str, str]:
    desktop_ids = [cue_id for cue_id, _ in CUE_QUESTIONS["design_freshness_desktop"]]
    mobile_ids = [cue_id for cue_id, _ in CUE_QUESTIONS["design_freshness_mobile"]]
    desktop_count = count_yes(cue_answers, desktop_ids)
    mobile_count = count_yes(cue_answers, mobile_ids)
    desktop_multi = cue_answers.get("multiple_areas_dated_desktop") == "yes"
    mobile_multi = cue_answers.get("multiple_areas_dated_mobile") == "yes"

    def severity(count: int, multiple: bool) -> str:
        if count >= 3 and multiple:
            return "severe"
        if count >= 2:
            return "moderate"
        if count == 1:
            return "minor"
        return "none"

    desktop = severity(desktop_count, desktop_multi)
    mobile = severity(mobile_count, mobile_multi)
    overall = desktop if SEVERITY_ORDER[desktop] >= SEVERITY_ORDER[mobile] else mobile
    return overall, desktop, mobile


def cue_factor_severities(cue_answers: dict) -> tuple[dict, str, str]:
    overall, desktop, mobile = freshness_severity(cue_answers)
    factors = {
        "design_freshness": overall,
        "readability": cues_to_severity(count_yes(cue_answers, [cid for cid, _ in CUE_QUESTIONS["readability"]]), "readability", cue_answers),
        "layout_mobile": cues_to_severity(count_yes(cue_answers, [cid for cid, _ in CUE_QUESTIONS["layout_mobile"]]), "layout_mobile", cue_answers),
        "hero_imagery": cues_to_severity(0, "hero_imagery", cue_answers),
        "image_quality": cues_to_severity(count_yes(cue_answers, [cid for cid, _ in CUE_QUESTIONS["image_quality"]]), "image_quality", cue_answers),
        "interactions": cues_to_severity(count_yes(cue_answers, [cid for cid, _ in CUE_QUESTIONS["interactions"]]), "interactions", cue_answers),
        "broken_images": "none",
    }
    return factors, desktop, mobile


def make_cue_prompt(business: str, website: str, page_flow_context: str) -> str:
    import nim_visual_cue_calibration as v6

    original_questions = v6.CUE_QUESTIONS
    v6.CUE_QUESTIONS = CUE_QUESTIONS
    try:
        prompt = v6.make_cue_prompt(business, website, page_flow_context)
    finally:
        v6.CUE_QUESTIONS = original_questions
    prompt = prompt.replace(
        "Assess this local-business website for redesign opportunity using only the attached screenshots.",
        "Assess this local-business website for redesign opportunity using only the attached screenshots. "
        "The set may include desktop_top, desktop_mid, desktop_lower, mobile_top, mobile_mid, and mobile_lower; "
        "use every supplied view and do not infer unseen content.",
    )
    prompt = prompt.replace(
        "Answer YES or NO to each question below based ONLY on what is visible in the screenshots.",
        "Answer YES or NO to each question below based ONLY on what is visible in every supplied screenshot. "
        "Use lower views to assess recurring readability, dated design, and blank placeholders.",
    )
    prompt = prompt.replace(
        "Visual decision rules: a project/gallery heading followed by a mostly empty image area is one minor issue that can support low Medium (50), never High alone. Dense hero copy plus a separate inquiry form/callout panel layered over the same photo can support High (75) when both cover substantial image area; a short headline and button alone do not count. Apply these rules across every site.",
        "Visual decision rules: count only concrete visible issues that affect reading, scanning, trust, or normal mobile use. Repeated major blank placeholders and recurring readability problems are material; ordinary whitespace is not. Severe mobile responsive failure may independently support High when key content or controls cannot be used normally. Dense hero copy plus a separate inquiry form/callout panel layered over the same photo can support High; a short headline and button alone do not count. Apply the same standards to every site.",
    )
    prompt = prompt.replace(
        "in mobile_top or mobile_mid. Vertical continuation below the screenshot does not count.",
        "in any supplied mobile view. Vertical continuation below the screenshot does not count.",
    )
    prompt = prompt.replace(
        "Inspect desktop_mid and mobile_mid closely.",
        "Inspect desktop_mid, mobile_mid, desktop_lower, and mobile_lower when supplied.",
    )
    return prompt
