"""Experimental v9 question set for full-page Lead Finder visual calibration.

This module is kept separate from the parity-tested v6 inventory until the
v9 cohort run passes both the Lead Finder agreement gate and the v6 control.
"""
from __future__ import annotations

from datetime import date

from nim_visual_cue_calibration import SEVERITY_ORDER, count_yes, cues_to_severity


CUE_QUESTIONS = {
    "design_freshness_desktop": [
        ("promo_overlay_desktop", 'Is there a hero banner with promotional overlay boxes or discount callouts (e.g., "SAVE BIG", "$X OFF", "Limited time")?'),
        ("small_logo_desktop", "Is the company logo small and non-prominent in the header (not a dominant brand element)?"),
        ("colored_hero_overlay_desktop", "Does the hero section use a colored overlay box (gray, teal, beige) over an image with text on top?"),
        ("fixed_width_desktop", "Does the page use a non-responsive fixed-width container with wide unused side margins on desktop?"),
        ("dated_graphics_desktop", "Are there unmistakably old-fashioned graphics such as starburst badges, beveled controls, glossy/3D effects, or ornamental clip-art logos? Do NOT count routine drop shadows, colored photo frames, rounded cards, strong colors, or large headlines by themselves."),
        ("constrained_column_desktop", "Is main content in a narrow constrained column rather than using available desktop viewport width?"),
        ("default_fonts_desktop", "Does typography use default system fonts with no clear heading-to-body hierarchy?"),
        ("dated_type_spacing_desktop", "Across desktop views, are at least three distinct dated pattern families visible across two or more major page areas? If yes, cite each distinct pattern and use the exact tags `Dated patterns: <pattern 1>; <pattern 2>; <pattern 3>; Major areas: <area 1>; <area 2>`. Pattern families may include gradient/gloss/3D treatment, dated logo/graphics, legacy saturated color blocking, traditional/decorative typography, dated navigation/controls, dated dividers/gallery styling, or rigid/legacy layout. Use area names header/navigation, hero, main content, gallery/portfolio, services, footer/contact. Do not count synonyms, routine shadows, card layouts, bold headlines, or a palette/type preference alone."),
        ("multiple_areas_dated_desktop", "Do three or more distinct dated pattern families appear across at least two major page areas? If yes, identify the patterns and both areas using `Dated patterns: ...; Major areas: ...` evidence tags; do not count synonyms or preferences."),
    ],
    "design_freshness_mobile": [
        ("promo_overlay_mobile", "Is there a hero banner with promotional overlay boxes or discount callouts on mobile?"),
        ("small_logo_mobile", "Is the company logo small and non-prominent in the mobile header?"),
        ("colored_hero_overlay_mobile", "Does the mobile hero section use a colored overlay box over an image with text on top?"),
        ("fixed_width_mobile", "Does content appear cramped or fixed-width rather than using full mobile viewport width?"),
        ("dated_graphics_mobile", "Are there unmistakably old-fashioned graphics visible on mobile, such as starburst badges, beveled controls, glossy/3D effects, or ornamental clip-art logos? Do NOT count routine drop shadows, colored photo frames, rounded cards, strong colors, or large headlines by themselves."),
        ("small_controls_mobile", "Are buttons/links too small to tap comfortably on mobile?"),
        ("dated_type_spacing_mobile", "Across mobile views, are at least three distinct dated pattern families visible across two or more major page areas? If yes, identify each pattern and both areas with `Dated patterns: ...; Major areas: ...` evidence tags. Use the named pattern families and areas in the desktop question; do not count synonyms or preferences."),
        ("multiple_areas_dated_mobile", "Do three or more distinct dated pattern families appear across at least two major page areas on mobile? If yes, identify the patterns and both areas with `Dated patterns: ...; Major areas: ...` evidence tags."),
    ],
    "readability": [
        ("small_body_text", "Are typical body paragraphs, bullet lists, card descriptions, or labels visibly small enough at the shown viewport size to require close reading?"),
        ("low_contrast_text", "Inspect desktop_bottom_text_detail and mobile_bottom_text_detail first, then desktop_bottom/mobile_bottom and lower views. Is any actual text hard to read because its letters are dark/black over dark navy/black illustrated shapes or backgrounds? Judge the text against the background directly behind the letters, not the lighter area nearby; dark lettering that crosses a dark tree/triangle/shape is low contrast even if adjacent sky or page color is light. Cite exact text, view, and background. Do not infer contrast from color names alone."),
        ("dense_paragraphs", "Are there long unbroken paragraphs or repeated dense blocks of copy, bullets, or cards that make scanning difficult, even when the content is broken into sections?"),
        ("recurring_readability_problem", "Across the supplied views, do small, low-contrast, or dense text problems recur in at least two distinct prominent sections and materially slow reading or scanning? Cite both sections; a long page alone is not enough."),
        ("bottom_dark_text_legibility", "Using desktop_bottom_text_detail and mobile_bottom_text_detail, is dark/black text over the dark illustrated shapes practically difficult to read in both views? Answer yes only if both crops show text crossing dark background regions; cite the exact text in each crop."),
    ],
    "layout_mobile": [
        ("mobile_horizontal_clipping", "Is content clipped at left/right edges on mobile?"),
        ("small_tap_targets", "Are buttons/links too small to tap comfortably on mobile?"),
        ("horizontal_scroll_needed", "Does the page require horizontal scrolling on mobile?"),
        ("navigation_usability_failure", "Compare the ordered four panels labeled desktop_scroll_1..4 inside desktop_scroll_sequence and mobile_scroll_1..4 inside mobile_scroll_sequence. These panels were captured during successive wheel scrolling. Does navigation glitch, jump, duplicate, disappear, overlap page content, or clip important labels/links during the scroll sequence so users cannot use it? Cite at least two panel labels and what changes or becomes blocked. A normal sticky header, a static off-screen menu, or one minor alignment flaw is not by itself a scroll glitch."),
        ("scroll_navigation_glitch", "Across the four ordered panels labeled desktop_scroll_1..4 and mobile_scroll_1..4 in the two scroll-sequence contact sheets, does the navigation visibly change position/state incorrectly while scrolling (jump, flicker into duplicate controls, overlap content, or lose/clamp key links)? Answer yes only with a concrete difference between at least two sequential panels; a stable sticky header or ordinary viewport clipping is no. Name the panel labels and visible change."),
        ("mobile_navigation_clipped", "Inspect mobile_top, mobile_mid, mobile_lower, and mobile_bottom. Is the primary navigation itself unusable because its links extend beyond the mobile viewport, are horizontally clipped, or cannot be reached without horizontal scrolling? This includes a plain horizontal link row even when no menu toggle or <nav> element exists. Answer yes only when the supplied screenshots show primary navigation links cut off or unreachable; cite the view and visible link text/edge. Do not count ordinary page content clipping alone."),
        ("responsive_header_hitbox_overlap", "If the provided responsive_navigation_audit reports confirmed_overlap, answer yes and cite its viewport width, primary navigation link, and overlapping header control. This audit checks common phone, tablet, and compact desktop widths; a clear 390px hamburger view does not cancel an overlap at a wider tested width. If the audit is clear, not_run, or absent, answer no unless screenshots independently show the same header-control overlap."),
        ("mobile_menu_layout_failure", "Inspect the right-hand panel of the labeled mobile_top comparison image, captured after a safe tap on the mobile navigation toggle. Is the opened menu itself unusable because its important links are clipped, covered, too small to tap, unreadable, or blocked by overlapping page content? Answer yes only for a concrete obstruction or legibility/usability failure visible in that panel; if no comparison panel is present or no clear failure is visible, answer no. Cite the mobile_top opened-menu panel and affected links/obstruction."),
        ("severe_mobile_failure", "Across the supplied mobile views, are important elements repeatedly unusable because the hero headline is cut off AND the primary action is mostly outside the viewport, or because major content is squeezed into a narrow strip? Cite both affected elements and views. One clipped navigation label, a headline that remains readable, or a partly visible button alone is not severe."),
    ],
    "hero_imagery": [
        ("generic_stock_photo", "Is the hero image a generic stock photo unrelated to the specific business?"),
        ("no_hero_image", "Is there no hero image at all in the top viewport?"),
        ("hero_promo_overlay", 'Does the hero section have promotional overlay boxes or discount callouts (e.g. "$X OFF", "SAVE BIG") overlaid on the image?'),
        ("dated_nav_buttons", "Are there dated navigation buttons (beveled, rounded pill-style, glossy) in the header/hero area?"),
        ("image_text_obstruction", "In desktop_top or mobile_top, does the same photographic hero carry BOTH (1) a headline plus at least three separate claim/benefit lines layered over the photo AND (2) a separate inquiry form panel with visible text-entry fields (such as name, phone, or email)? Answer yes only when the copy and form together cover meaningful parts of the photo. Cite the screenshot, copy block, form fields, and obscured image area. A normal headline, one brief sentence, and one/two CTA buttons are no; ordinary buttons are not form fields."),
    ],
    "page_flow": [
        ("large_blank_section_gap", 'Inspect desktop_mid and mobile_mid closely. Is a project/gallery heading such as "Recent Projects," "Our Work," or "Gallery" visible with no project photo beneath it, followed by a mostly empty white region filling more than half of the remaining screenshot? Answer yes only for this heading-then-empty-gallery pattern. A blank top/hero capture with no project heading is no. Cite the heading and screenshot.'),
    ],
    "image_quality": [
        ("blurry_images", "Are visible images blurry or out of focus?"),
        ("inconsistent_imagery", "Do visible business images have materially inconsistent quality, crop, style, or relevance that weakens trust? Cite the exact screenshots and images; do not infer age or quality from filenames, and do not count stylistic variety alone."),
        ("blank_logo_content_placeholders", "Do prominent logo or content grids contain conspicuous empty placeholder slots among populated items, interrupting an otherwise polished section? Cite the view and section."),
        ("large_blank_placeholder_module", "Across any supplied view, is a large striped, unloaded-looking, or otherwise empty media/content module visibly interrupting the page? This is separate from ordinary whitespace and the specific empty-gallery-heading pattern. Cite the view and affected module."),
        ("dominant_blank_hero_placeholder", "Does a supplied top or lower view show a large pale striped/skeleton-loading media area with no actual image or useful content, occupying most of the visible viewport? Cite the view. A decorative striped background behind visible text/content is no."),
    ],
    "interactions": [("non_functional_buttons", "Do buttons appear non-functional or broken?")],
    "screenshot_freshness": [
        ("outdated_copyright_footer_visual", f"Inspect desktop_bottom_text_detail, mobile_bottom_text_detail, desktop_bottom, and mobile_bottom. Is an explicit copyright year visible in any footer/contact screenshot and more than two years older than the current year {date.today().year}? Answer yes only when the exact ©/copyright year is legible in the supplied screenshot; cite the year and screenshot. Do not infer a copyright date from other page dates or site style."),
    ],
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
        "The set may include desktop_top, desktop_mid, desktop_lower, desktop_bottom, mobile_top, mobile_mid, mobile_lower, and mobile_bottom; "
        "use every supplied view and do not infer unseen content.",
    )
    prompt = prompt.replace(
        "For every question answer YES, NO, or NOT_VISIBLE based ONLY on the supplied screenshots. NO means the relevant area is visible and the cue is absent. NOT_VISIBLE means the screenshot set does not show enough evidence to answer.",
        "For every question answer YES, NO, or NOT_VISIBLE based ONLY on the supplied screenshots. NO means the relevant area is visible and the cue is absent. NOT_VISIBLE means the screenshot set does not show enough evidence to answer. Use lower and bottom views to assess recurring readability, dated design, and blank placeholders.",
    )
    prompt = prompt.replace(
        "Visual decision rules: a project/gallery heading followed by a mostly empty image area is one minor issue that can support low Medium (50), never High alone. Dense hero copy plus a separate inquiry form/callout panel layered over the same photo can support High (75) when both cover substantial image area; a short headline and button alone do not count. Apply these rules across every site.",
        "Visual decision rules: count only concrete visible issues that affect reading, scanning, trust, or normal mobile use. Repeated major blank placeholders and recurring readability problems are material; ordinary whitespace is not. Repeated visibly broken navigation that blocks access to or reading of page sections can independently support High when at least two of three replicates identify it. Severe text legibility can independently support High when text is not practically readable in the supplied views. Severe mobile responsive failure may independently support High when a hero headline and primary action are both unusable across mobile views. Dense hero copy plus a separate inquiry form with visible fields over the same photo can support High; ordinary headline copy and CTA buttons do not count. Do not treat routine shadows, rounded cards, or large headlines as dated by themselves. Apply the same standards to every site.",
    )
    prompt = prompt.replace(
        "in mobile_top or mobile_mid. Vertical continuation below the screenshot does not count.",
        "in any supplied mobile view. Vertical continuation below the screenshot does not count.",
    )
    prompt = prompt.replace(
        "Inspect desktop_mid and mobile_mid closely.",
        "Inspect desktop_mid, mobile_mid, desktop_lower, and mobile_lower when supplied.",
    )
    prompt += (
        "\nOUTPUT COMPACTNESS: include every requested cue key exactly once. For YES or NOT_VISIBLE cues, keep each evidence note "
        "to at most 20 words and cite the screenshot plus visible element, or identify the missing area/view. NO cues need no evidence. "
        "Keep the design_freshness_justification under 25 words. Do not omit later cue groups."
    )
    return prompt
