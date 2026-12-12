"""Shared factor-based visual opportunity scoring contract."""
from __future__ import annotations

import re


ASSESSMENT_VERSION = "fixed-factors-v25"

FACTORS = {
    "hero_imagery": "Hero imagery",
    "image_quality": "Image quality",
    "design_freshness": "Design freshness",
    "readability": "Readability",
    "layout_mobile": "Layout and mobile use",
    "broken_images": "Broken images",
    "interactions": "Interactions",
}
SEVERITY_POINTS = {"none": 0, "minor": 5, "moderate": 25, "severe": 50}
DESIGN_FRESHNESS_POINTS = {"none": 0, "minor": 5, "moderate": 50, "severe": 60}
STALE_COPYRIGHT_POINTS_OVER_TWO_YEARS = 15
STALE_COPYRIGHT_POINTS_ONE_OR_TWO_YEARS = 5
DATED_STYLE_OLD_COPYRIGHT_BONUS = 20
HTTP_ONLY_TRANSPORT_POINTS = 55
RESPONSIVE_NAVIGATION_MEDIUM_FLOOR = 50
# Interaction audit findings support redesign triage, but should not outweigh
# visual evidence. Broken customer-facing images are scored as visual defects.
TECHNICAL_SEVERITY_POINTS = {"none": 0, "minor": 1, "moderate": 5, "severe": 10}
FACTOR_SOURCES = {
    "hero_imagery": "screenshots_and_script_audit", "image_quality": "screenshots",
    "design_freshness": "screenshots", "readability": "screenshots",
    "layout_mobile": "screenshots", "broken_images": "script_audit",
    "interactions": "script_audit",
}
SHARED_CUE_CHECKLIST = (
    "Inspect the same six cue categories: pervasive dated visual identity; dated or inconsistent imagery; "
    "broken or missing images; navigation usability; text readability; and footer copyright age. "
    "Also check measured mobile horizontal overflow across major page areas. "
    "For every supported issue, identify the cue, screenshot filename or script-audit source, major page area, "
    "and concrete user impact. Python reports the deterministic point impact for each cue. If a cue is not shown, "
    "say `not visible in these captures`; do not convert unseen evidence into a clean/none finding. Use the "
    "script audit for source-backed broken-image, failed hero-asset, and copyright evidence."
)


def classify_broken_image_audit(images: dict | None) -> dict:
    """Separate source-backed visible failures from ambiguous browser noise."""
    images = images or {}
    records = images.get("images") or []
    request_failures = images.get("request_failures") or []
    explicitly_unattributed = images.get("unattributed_request_failures") or []
    explicitly_unresolved = images.get("unresolved_images") or []
    transient_failures = images.get("transient_request_failures") or []

    def usable_url(value) -> str:
        value = str(value or "").strip()
        return value if value.startswith(("http://", "https://", "data:image/", "blob:")) else ""

    referenced_urls = set()
    for item in records:
        if isinstance(item, dict):
            for key in ("url", "current_url", "declared_url"):
                value = usable_url(item.get(key))
                if value:
                    referenced_urls.add(value)

    confirmed_records = []
    unresolved_records = list(explicitly_unresolved)
    for item in records:
        if not isinstance(item, dict):
            continue
        url = next((usable_url(item.get(key)) for key in ("url", "current_url", "declared_url")
                    if usable_url(item.get(key))), "")
        if url and item.get("visible", True) is not False:
            confirmed_records.append(item)
        elif not url:
            unresolved_records.append(item)

    matched_failures = [item for item in request_failures
                        if isinstance(item, dict) and usable_url(item.get("url")) in referenced_urls]
    unmatched_failures = list(explicitly_unattributed) + [
        item for item in request_failures
        if not isinstance(item, dict) or usable_url(item.get("url")) not in referenced_urls
    ]
    confirmed_urls = {next((usable_url(item.get(key)) for key in ("url", "current_url", "declared_url")
                            if usable_url(item.get(key))), "") for item in confirmed_records}
    confirmed_urls.update(usable_url(item.get("url")) for item in matched_failures
                          if isinstance(item, dict) and usable_url(item.get("url")))

    # Old ledgers only retained a count. Without item-level provenance, do not
    # reinterpret a nonzero count as harmless browser noise.
    legacy_unexplained_count = (
        not records and not request_failures and int(images.get("failed_image_count", 0) or 0) > 0
    )
    confirmed_count = max(len(confirmed_urls), int(images.get("confirmed_failed_image_count", 0) or 0))
    if legacy_unexplained_count:
        confirmed_count = max(confirmed_count, int(images.get("failed_image_count", 0) or 0))
    ambiguous_count = len(unresolved_records) + len(unmatched_failures) + len(transient_failures)
    raw_count = int(images.get("reported_failed_image_count", images.get("failed_image_count", 0)) or 0)
    raw_count = max(raw_count, len(records) + len(request_failures) + len(transient_failures))
    fallback_allowed = confirmed_count == 0
    status = str(images.get("status", "not_run")).casefold()
    if fallback_allowed and ambiguous_count and status == "issues_found":
        status = "screenshot_fallback"
    return {
        "status": status,
        "confirmed_failed_image_count": confirmed_count,
        "reported_failed_image_count": raw_count,
        "unresolved_images": unresolved_records,
        "unattributed_request_failures": unmatched_failures,
        "transient_request_failures": transient_failures,
        "screenshot_fallback_allowed": bool(fallback_allowed),
    }


def broken_image_severity(images: dict | None, confirmed_count: int) -> str:
    """Rate confirmed, visible failed content images by prominence and count."""
    if confirmed_count >= 2:
        return "severe"
    for item in (images or {}).get("images", []) or []:
        if not isinstance(item, dict) or item.get("visible", True) is False:
            continue
        if not (item.get("failed") or item.get("result") in {"broken", "request_failed"}):
            continue
        try:
            area = int(item.get("rendered_width", 0) or 0) * int(item.get("rendered_height", 0) or 0)
        except (TypeError, ValueError):
            area = 0
        if area >= 48_000:
            return "severe"
    return "moderate" if confirmed_count else "none"


def http_only_transport_status(audit: dict | None) -> str:
    """Read the audited final-page transport signal; HTTP subresources do not count."""
    value = ((audit or {}).get("signals") or {}).get("no_https")
    if value == "issue" or value is True:
        return "http_only_observed"
    if value == "clear" or value is False:
        return "https_observed"
    return "unknown"


def _source_matches(key: str, source) -> bool:
    """Accept common harmless spellings while enforcing factor provenance."""
    value = re.sub(r"[^a-z]+", "_", str(source or "").casefold()).strip("_")
    expected = FACTOR_SOURCES[key]
    aliases = {"screenshots": {"screenshots", "screenshot", "visual", "visual_review", "image_review"},
               "script_audit": {"script_audit", "script", "audit", "automated_audit"}}
    if value == "screenshots_and_script_audit":
        return True
    if expected == "screenshots_and_script_audit":
        return value in aliases["screenshots"]
    return value in aliases[expected]


def parse_factor_assessments(response_text: str, review: dict) -> dict:
    """Parse fixed factor assessments from labeled text or JSON review data."""
    factors = review.get("factor_assessments") or review.get("factors")
    result = {}
    if isinstance(factors, dict):
        for key, item in factors.items():
            if isinstance(item, dict):
                result[key] = {**item, "state_explicit": bool(item.get("state"))}
    label_to_key = {label.casefold(): key for key, label in FACTORS.items()}
    labels = "|".join(re.escape(label) for label in FACTORS.values())
    pattern = re.compile(
        rf"(?P<label>{labels})\s*:\s*(?:(?P<state>assessed|not[_ -]applicable|uncertain)(?:\s*\((?P<severity>none|minor|moderate|severe)\)|\s+(?P<plain_severity>none|minor|moderate|severe))?|(?P<legacy_severity>none|minor|moderate|severe|not[_ -]assessable))\s*(?:—|--|-|�)\s*",
        flags=re.IGNORECASE,
    )
    matches = list(pattern.finditer(response_text))
    for index, match in enumerate(matches):
        key = label_to_key[match.group("label").casefold()]
        evidence_end = matches[index + 1].start() if index + 1 < len(matches) else len(response_text)
        evidence = response_text[match.end():evidence_end].strip()
        # Model responses often add sentence punctuation after the required
        # source tag (for example, ``Source=screenshots.``). Accept that
        # harmless formatting while keeping the tag anchored at the end so
        # arbitrary prose cannot satisfy the source requirement.
        source_match = re.search(
            r"\s*;?\s*source\s*=\s*(screenshots_and_script_audit|screenshots?|script[_ -]?audit|script|visual(?:[_ -]review)?|image[_ -]review|audit|automated[_ -]audit)"
            r"(?:\s*\([^)]*\))?"
            r"(?:\s+and\s+page[- ]flow measurements)?"
            r"(?:\s*;\s*(?:supplementary|supporting)\s+page[- ]flow evidence\s*=\s*script_audit)?"
            r"\s*[.,;:!?]*\s*$",
            evidence,
            flags=re.I,
        )
        source = source_match.group(1).casefold() if source_match else None
        if source_match:
            evidence = evidence[:source_match.start()].strip()
        # Some model UIs flatten the entire factor answer into a single paragraph.
        # Ignore the section heading and unrelated content before the first factor.
        if evidence:
            state = match.group("state")
            severity = (match.group("severity") or match.group("plain_severity")
                        or match.group("legacy_severity"))
            state = (state or ("uncertain" if severity and severity.casefold().replace("-", "_") == "not_assessable" else "assessed"))
            state = state.casefold().replace(" ", "_").replace("-", "_")
            severity = severity.casefold().replace(" ", "_").replace("-", "_") if severity else None
            # Prefer the human-readable factor lines when both they and a
            # structured object are present. Chat UIs sometimes serialize a
            # stale or malformed JSON copy alongside a correct text answer.
            result[key] = {"state": state, "state_explicit": bool(match.group("state")),
                           "severity": severity, "evidence": evidence, "source": source}
    return result


def has_complete_response_scorecard(response_text: str, review: dict | None = None) -> bool:
    """Return true only when the response has a factor-only, evidence-complete contract."""
    review = review or {}
    if "visual_opportunity_score" in review or "visual_verdict" in review:
        return False
    if re.search(r"^\s*(?:Visual opportunity score|Verdict)\s*:", response_text,
                 re.IGNORECASE | re.MULTILINE):
        return False
    factors = parse_factor_assessments(response_text, review)
    if set(factors) != set(FACTORS):
        return False
    for key in FACTORS:
        item = factors[key]
        if not isinstance(item, dict):
            return False
        if not item.get("state_explicit"):
            return False
        if item.get("state") not in {"assessed", "not_applicable", "uncertain"}:
            return False
        if not isinstance(item.get("evidence"), str) or not item["evidence"].strip():
            return False
        if not item.get("source") or not _source_matches(key, item.get("source")):
            return False
        if item.get("state") == "assessed" and item.get("severity") not in SEVERITY_POINTS:
            return False
        if item.get("state") != "assessed" and item.get("severity") is not None:
            return False
    return True


def has_prominent_first_view_video(audit: dict | None) -> bool:
    """Recognize a substantial first-view video even when no frame decoded."""
    hero = (audit or {}).get("hero_media") or {}
    for view in (hero.get("desktop") or {}, hero.get("mobile") or {}):
        for media in view.get("media_candidates") or []:
            if not isinstance(media, dict) or str(media.get("type", "")).casefold() != "video":
                continue
            try:
                width = float(media.get("visibleWidth", media.get("width", 0)) or 0)
                height = float(media.get("visibleHeight", media.get("height", 0)) or 0)
                area_percent = float(media.get("viewportAreaPercent", media.get("viewport_area_percent", 0)) or 0)
            except (TypeError, ValueError):
                continue
            if media.get("prominent") is True or (width >= 120 and height >= 90 and area_percent >= 8):
                return True
    return False


def apply_first_view_video_overrides(factors: dict, audit: dict | None) -> bool:
    """Make a qualifying hero video neutral for hero and image-quality factors."""
    if not has_prominent_first_view_video(audit):
        return False
    evidence = (
        "Script measurements identify a substantial video element in the first viewport. Per the rubric, it is "
        "assumed to play and can show multiple examples; hero imagery and image quality therefore pass with zero "
        "points, even when Chromium did not decode a frame or the still screenshots omit project photos."
    )
    for key in ("hero_imagery", "image_quality"):
        factors[key] = {
            "state": "assessed", "severity": "none", "evidence": evidence,
            "source": "screenshots_and_script_audit",
        }
    return True


def _screenshot_explicitly_finds_no_broken_images(item: dict | None) -> bool:
    item = item or {}
    source = re.sub(r"[^a-z]+", "_", str(item.get("source") or "").casefold()).strip("_")
    evidence = str(item.get("evidence") or "")
    if "screenshot" not in source or "screenshot" not in evidence.casefold():
        return False
    no_failure = re.search(
        r"\b(?:no|none|not visible|not apparent|not observed|cannot see|can't see)\b"
        r".{0,100}\b(?:broken|failed|missing)\s+(?:image|photo|picture)s?\b"
        r"|\b(?:broken|failed|missing)\s+(?:image|photo|picture)s?\b.{0,100}\b(?:not visible|not apparent|not observed|none visible)\b",
        evidence, re.IGNORECASE | re.DOTALL,
    )
    return bool(no_failure)


def mobile_content_overflow_audit(audit: dict | None) -> dict:
    """Confirm pervasive mobile clipping from measured content-image bounds."""
    flow = (audit or {}).get("visual_page_flow") or {}
    mobile = flow.get("mobile") or {}
    viewport = mobile.get("viewport") or {}
    try:
        viewport_width = int(viewport.get("width") or 0)
    except (TypeError, ValueError):
        viewport_width = 0
    if not 300 <= viewport_width <= 430:
        return {"status": "not_assessed", "viewport_width": viewport_width or None,
                "overflowing_images": [], "page_areas": []}

    overflowing = []
    for item in mobile.get("content_images") or []:
        if not isinstance(item, dict):
            continue
        try:
            x = int(item.get("x"))
            y = int(item.get("document_y"))
            width = int(item.get("width"))
            height = int(item.get("height"))
        except (TypeError, ValueError):
            continue
        visible_width = max(0, min(viewport_width, x + width) - max(0, x))
        clipped_fraction = 1 - visible_width / max(1, width)
        if width >= viewport_width * 1.15 and height >= 100 and clipped_fraction >= 0.2:
            overflowing.append({"x": x, "document_y": y, "width": width, "height": height,
                                "clipped_fraction": round(clipped_fraction, 2),
                                "alt": str(item.get("alt") or "")[:120]})

    # Group images by vertically distinct sections, so one intentional carousel
    # does not count as a page-wide responsive failure.
    areas: list[list[int]] = []
    for item in sorted(overflowing, key=lambda value: value["document_y"]):
        area = next((group for group in areas
                     if abs(item["document_y"] - group[0]) < 300), None)
        if area is None:
            areas.append([item["document_y"]])
        else:
            area.append(item["document_y"])
    distinct_area_positions = [group[0] for group in areas]
    confirmed = len(overflowing) >= 2 and len(distinct_area_positions) >= 2
    if confirmed:
        examples = "; ".join(
            f"x={item['x']}px, y={item['document_y']}px, width={item['width']}px "
            f"({round(item['clipped_fraction'] * 100)}% outside)"
            for item in overflowing[:4]
        )
        evidence = (f"At a {viewport_width}px mobile viewport, {len(overflowing)} large content images "
                    f"extend beyond the viewport in {len(distinct_area_positions)} separate page areas "
                    f"(document y positions {', '.join(map(str, distinct_area_positions[:5]))}px). "
                    f"Measured examples: {examples}. Major imagery is visibly clipped or unreachable "
                    "within the mobile viewport.")
    else:
        evidence = (f"The measured {viewport_width}px mobile viewport did not show large content images "
                    "clipped across two separate page areas.")
    return {"status": "severe_confirmed" if confirmed else "not_confirmed",
            "high_floor_qualified": confirmed, "viewport_width": viewport_width,
            "overflowing_images": overflowing, "page_areas": distinct_area_positions,
            "evidence": evidence}


def apply_mobile_content_overflow_evidence(factors: dict, audit: dict | None) -> dict:
    """Apply shared geometry evidence to the mobile-layout factor and score floor."""
    audit = audit if isinstance(audit, dict) else {}
    measured = mobile_content_overflow_audit(audit)
    audit["mobile_layout_overflow"] = measured
    if measured.get("high_floor_qualified"):
        factors["layout_mobile"] = {
            "state": "assessed", "severity": "severe", "source": "script_audit",
            "evidence": measured["evidence"],
        }
    return measured


def enforce_script_audit_evidence(factors: dict, audit: dict, screenshots_available: bool = False) -> dict:
    """Prevent unavailable automated checks from being rated as clean."""
    apply_first_view_video_overrides(factors, audit)
    apply_mobile_content_overflow_evidence(factors, audit)
    image_status = (audit.get("broken_images") or {}).get("status", "not_run")
    images = audit.get("broken_images") or {}
    image_classification = classify_broken_image_audit(images)
    loading = images.get("lazy_loading") or {}
    pending_non_lazy = any(
        str((item or {}).get("loading", "")).casefold() != "lazy"
        for item in images.get("pending_images", []) or []
    )
    sample_sufficient = bool(loading.get("sample_sufficient")) or (
        int(loading.get("attempted", 0) or 0) >= 20
    )
    all_lazy_images_inspected = bool(loading.get("complete"))
    confirmed_failures = image_classification["confirmed_failed_image_count"]
    image_sample_accepted = (
        (image_status == "clear" and not pending_non_lazy)
        or (all_lazy_images_inspected and not pending_non_lazy)
        or (image_status == "sampled" and sample_sufficient and not pending_non_lazy)
    )
    fallback_available = screenshots_available and (
        bool(images.get("screenshot_fallback_allowed")) or image_classification["screenshot_fallback_allowed"]
    )
    factor = factors.get("broken_images") or {}
    screenshot_fallback_assessment = False
    if confirmed_failures:
        failed_records = [item for item in images.get("images", []) or []
                          if isinstance(item, dict) and item.get("visible", True) is not False
                          and (item.get("failed") or item.get("result") in {"broken", "request_failed"})]
        detail = ""
        labels = [str(item.get("alt") or "").strip() for item in failed_records]
        labels = [label for label in labels if label]
        if labels:
            detail = " Visible failed images include: " + ", ".join(labels[:4]) + "."
        factors["broken_images"] = {
            "state": "assessed",
            "severity": broken_image_severity(images, confirmed_failures),
            "source": "script_audit",
            "evidence": (f"Source-backed audit confirmed {confirmed_failures} visible customer-facing image(s) failed to load; "
                         "broken content images materially damage page presentation and trust." + detail),
        }
        screenshot_fallback_assessment = True
    elif fallback_available and _screenshot_explicitly_finds_no_broken_images(factor):
        factors["broken_images"] = {
            "state": "assessed", "severity": "none",
            "evidence": ("The script audit had only unresolved or uncorrelated image evidence. All four screenshots "
                         "were uploaded and show no visible broken image; this finding is limited to the captured views."),
            "source": "screenshots_and_script_audit",
        }
        screenshot_fallback_assessment = True
    elif fallback_available and factor.get("state") == "assessed" and "screenshot" in str(factor.get("source", "")).casefold():
        # A model assessment grounded in the supplied screenshots is a valid
        # fallback when the automated image check is inconclusive.
        screenshot_fallback_assessment = True
    elif image_sample_accepted:
        factors["broken_images"] = {
            "state": "assessed", "severity": "none",
            "evidence": ("The script inspected every discovered lazy-loaded image and found no confirmed broken images."
                         if all_lazy_images_inspected else
                         "The script completed its image audit with no confirmed broken images."
                         if image_status == "clear" else
                         f"The script inspected a sufficient sample of {loading.get('attempted', 20)} lazy-loaded images; "
                         "no confirmed broken images were found."),
            "source": "script_audit",
        }
    elif not screenshot_fallback_assessment:
        factors["broken_images"] = {
            "state": "uncertain", "severity": None,
            "evidence": f"Automated broken-image audit status is {image_status}; findings are incomplete.",
            "source": "script_audit",
        }
    interactions_status = (audit.get("broken_links_and_interactions") or {}).get("status", "not_run")
    interactions = audit.get("broken_links_and_interactions") or {}
    interaction_audit = interactions.get("interactions") or {}
    interaction_not_applicable = (
        interaction_audit.get("status") == "not_applicable"
        and interaction_audit.get("tested_count") == 0
        and not interaction_audit.get("findings")
    )
    available_count = interaction_audit.get("available_count")
    tested_count = interaction_audit.get("tested_count", 0)
    no_controls_to_test = (interaction_not_applicable and
                           (available_count == 0 or available_count is None))
    if interactions_status in {"clear", "issues_found"} and no_controls_to_test:
        # No safe controls is explicitly not applicable and contributes zero points.
        factors["interactions"] = {
            "state": "not_applicable", "severity": None,
            "evidence": "The audit found no safe menu, tab, or disclosure controls to test.",
            "source": "script_audit",
        }
    elif available_count is not None and available_count > tested_count:
        factors["interactions"] = {
            "state": "uncertain", "severity": None,
            "evidence": f"{available_count} safe controls were found but only {tested_count} were tested; interaction evidence is incomplete.",
            "source": "script_audit",
        }
    elif (interactions_status not in {"clear", "issues_found"}
          or interaction_audit.get("status") not in {"clear", "issues_found"}):
        factors["interactions"] = {
            "state": "uncertain", "severity": None,
            "evidence": f"Automated links/interactions audit status is {interactions_status}; findings are unavailable.",
            "source": "script_audit",
        }
    return factors


def apply_responsive_navigation_audit(factors: dict, audit: dict | None) -> bool:
    """Promote visually supported header hitbox collisions to a mobile layout issue."""
    audit = audit or {}
    navigation = audit.get("responsive_navigation_audit") or {}
    findings = navigation.get("findings") or []
    if navigation.get("status") != "confirmed_overlap" or not findings:
        return False
    examples = []
    for finding in findings[:4]:
        link = finding.get("navigation_link") or {}
        control = finding.get("overlapping_control") or {}
        width = finding.get("viewport_width")
        label = str(link.get("label") or link.get("href") or "primary navigation link").strip()
        obstacle = str(control.get("label") or control.get("href") or "another header control").strip()
        percent = finding.get("navigation_link_occluded_percent")
        examples.append(f"at {width}px, {obstacle} overlaps {label} ({percent}% of its hit area)")
    evidence = (
        "A responsive browser audit found independently clickable header controls covering primary navigation "
        "links at tested viewport widths: " + "; ".join(examples) +
        ". This is a confirmed navigation/layout obstruction, not horizontal document overflow."
    )
    current = factors.get("layout_mobile") or {}
    severity_order = {"none": 0, "minor": 1, "moderate": 2, "severe": 3}
    current_severity = str(current.get("severity") or "none").casefold()
    if current.get("state") != "assessed" or severity_order.get(current_severity, 0) < severity_order["moderate"]:
        factors["layout_mobile"] = {
            "state": "assessed", "severity": "moderate", "source": "screenshots_and_script_audit",
            "evidence": evidence,
        }
    elif evidence not in str(current.get("evidence") or ""):
        current["evidence"] = (str(current.get("evidence") or "").strip() + " " + evidence).strip()
        current["source"] = "screenshots_and_script_audit"
        factors["layout_mobile"] = current
    return True


def normalize_and_score(
    factors: dict,
    audit: dict | None = None,
    *,
    stale_copyright_points_over_two_years: int = STALE_COPYRIGHT_POINTS_OVER_TWO_YEARS,
) -> dict:
    """Validate factor evidence and apply deterministic floors for major redesign signals."""
    factors = dict(factors or {})
    hero_video_present = apply_first_view_video_overrides(factors, audit or {})
    responsive_navigation_confirmed = apply_responsive_navigation_audit(factors, audit or {})
    hero = (audit or {}).get("hero_media") or {}
    hero_status = "present" if hero_video_present else str(hero.get("status", "unknown")).casefold()
    hero_absence_points = 45 if hero_status == "absent" else 0
    http_status = http_only_transport_status(audit)
    http_only_points = HTTP_ONLY_TRANSPORT_POINTS if http_status == "http_only_observed" else 0
    normalized = {}
    errors = []
    uncertain = []
    unexpected = sorted(set(factors) - set(FACTORS))
    if unexpected:
        errors.append("unexpected scoring factor(s): " + ", ".join(unexpected))
    for key, label in FACTORS.items():
        item = factors.get(key)
        if not isinstance(item, dict):
            errors.append(f"required factor assessment missing: {key}")
            continue
        state = str(item.get("state", "")).strip().casefold().replace(" ", "_").replace("-", "_")
        severity_value = item.get("severity")
        severity = str(severity_value or "").strip().casefold().replace(" ", "_").replace("-", "_")
        evidence = item.get("evidence")
        source = item.get("source")
        if state not in {"assessed", "not_applicable", "uncertain"}:
            errors.append(f"{key} state must be assessed, not_applicable, or uncertain")
            continue
        if key == "broken_images" and state == "not_applicable":
            errors.append("broken_images must be assessed or uncertain; it can never be not_applicable")
            continue
        if state == "assessed" and severity not in SEVERITY_POINTS:
            errors.append(f"{key} assessed severity must be none, minor, moderate, or severe")
            continue
        if state in {"not_applicable", "uncertain"} and severity:
            errors.append(f"{key} {state} assessment must not include a severity")
            continue
        if not isinstance(evidence, str) or not evidence.strip():
            errors.append(f"{key} requires specific supporting evidence or a reason it cannot be assessed")
            continue
        # The source is fixed by the factor schema. Preserve any model supplied
        # label for diagnostics, but do not reject useful evidence over a
        # harmless label variation (or a wrong label in the parallel JSON).
        reported_source = source
        canonical_source = FACTOR_SOURCES[key]
        normalized_source = re.sub(r"[^a-z]+", "_", str(source or "").casefold()).strip("_")
        if key in {"broken_images", "layout_mobile"} and normalized_source == "screenshots_and_script_audit":
            canonical_source = normalized_source
        if state == "uncertain":
            uncertain.append(key)
        normalized[key] = {
            "label": label,
            "state": state,
            "severity": severity if state == "assessed" else None,
            "evidence": evidence.strip(),
            "source": canonical_source,
            "reported_source": reported_source,
        }
    if errors:
        return {"errors": errors, "factors": normalized, "score": None, "verdict": "uncertain",
                "uncertain_factors": uncertain, "hero_media_status": hero_status,
                "hero_media_absence_points": hero_absence_points, "hero_video_present": hero_video_present,
                "http_only_transport_status": http_status, "http_only_points": http_only_points}
    availability = (audit or {}).get("site_availability") or {}
    if availability.get("status") == "parked_or_expired":
        return {"errors": [], "factors": normalized, "score": 0, "verdict": "pass",
                "uncertain_factors": uncertain, "hero_media_status": hero_status,
                "hero_media_absence_points": hero_absence_points, "hero_video_present": hero_video_present,
                "http_only_transport_status": http_status, "http_only_points": http_only_points,
                "site_availability_override": {
                    "status": "parked_or_expired", "score": 0, "verdict": "pass",
                    "source": availability.get("source"), "evidence": availability.get("evidence"),
                    "policy": "Skip parked or expired domains as prospects, regardless of visual redesign cues.",
                }}
    if uncertain:
        return {"errors": [], "factors": normalized, "score": None, "verdict": "uncertain",
                "uncertain_factors": uncertain, "hero_media_status": hero_status,
                "hero_media_absence_points": hero_absence_points, "hero_video_present": hero_video_present,
                "http_only_transport_status": http_status, "http_only_points": http_only_points}
    points = {}
    for key, item in normalized.items():
        if item["state"] != "assessed":
            points[key] = 0
        elif key == "design_freshness":
            points[key] = DESIGN_FRESHNESS_POINTS[item["severity"]]
        elif key == "interactions":
            points[key] = TECHNICAL_SEVERITY_POINTS[item["severity"]]
        else:
            points[key] = SEVERITY_POINTS[item["severity"]]

    # An old displayed copyright date is separate, source-backed evidence.
    # When it accompanies moderate/severe dated styling, its corroboration
    # bonus raises the combined score without assigning design severity alone.
    dated_design_floor_points = 0
    copyright_signal = (audit or {}).get("copyright_footer_signal") or {}
    current_year = copyright_signal.get("current_year")
    displayed_years = copyright_signal.get("displayed_years") or []
    valid_years = [year for year in displayed_years
                   if isinstance(year, int) and not isinstance(year, bool)]
    year_ages = ([current_year - year for year in valid_years]
                 if isinstance(current_year, int) and not isinstance(current_year, bool) else [])
    stale_copyright_is_old = any(age > 2 for age in year_ages)
    stale_copyright_points = (
        stale_copyright_points_over_two_years if stale_copyright_is_old
        else STALE_COPYRIGHT_POINTS_ONE_OR_TWO_YEARS if any(age > 0 for age in year_ages)
        else 0
    )
    dated_style_severity = (normalized.get("design_freshness") or {}).get("severity")
    dated_style_corroboration_points = (
        DATED_STYLE_OLD_COPYRIGHT_BONUS
        if stale_copyright_is_old and dated_style_severity in {"moderate", "severe"}
        else 0
    )
    if hero_absence_points:
        # The missing first-view image/video is one named issue. It replaces a
        # weaker model rating for that same root cause and never double-counts it.
        points["hero_imagery"] = max(points.get("hero_imagery", 0), hero_absence_points)
    if hero_video_present:
        # User rubric: a prominent first-view video is assumed to play and
        # makes the hero-imagery factor neutral regardless of model judgment.
        points["hero_imagery"] = 0
    score_before_mobile_layout_floor = min(
        100, sum(points.values()) + stale_copyright_points
        + dated_style_corroboration_points + http_only_points
    )
    mobile_layout_overflow = (audit or {}).get("mobile_layout_overflow") or mobile_content_overflow_audit(audit)
    mobile_layout_high_floor_points = (
        max(0, 75 - score_before_mobile_layout_floor)
        if mobile_layout_overflow.get("high_floor_qualified") else 0
    )
    score_before_responsive_navigation_floor = min(
        100, score_before_mobile_layout_floor + mobile_layout_high_floor_points
    )
    responsive_navigation_floor_points = (
        max(0, RESPONSIVE_NAVIGATION_MEDIUM_FLOOR - score_before_responsive_navigation_floor)
        if responsive_navigation_confirmed else 0
    )
    score = min(100, score_before_responsive_navigation_floor + responsive_navigation_floor_points)
    verdict = "pass" if score < 50 else "medium" if score < 75 else "high"
    score_contributions = [
        {"cue": key, "source": item["source"], "severity": item["severity"],
         "state": item["state"], "evidence": item["evidence"], "points": points.get(key, 0)}
        for key, item in normalized.items()
    ]
    if stale_copyright_points:
        score_contributions.append({
            "cue": "outdated_copyright_footer", "source": "script_audit",
            "evidence": (f"Displayed footer year(s): {', '.join(map(str, valid_years))}; "
                         f"current year: {current_year}."),
            "points": stale_copyright_points,
        })
    if dated_style_corroboration_points:
        score_contributions.append({
            "cue": "old_copyright_corroborates_dated_style", "source": "script_audit+screenshots",
            "evidence": "A copyright year more than two years old corroborates moderate or severe dated styling.",
            "points": dated_style_corroboration_points,
        })
    if hero_absence_points:
        score_contributions.append({
            "cue": "confirmed_absent_first_view_hero_media", "source": "script_audit+screenshots",
            "evidence": "The audit confirms no prominent first-view image, video, or background image.",
            "points": hero_absence_points,
        })
    if http_only_points:
        score_contributions.append({
            "cue": "http_only_final_page", "source": "script_audit",
            "evidence": "The final page is HTTP-only.", "points": http_only_points,
        })
    if mobile_layout_high_floor_points:
        score_contributions.append({
            "cue": "pervasive_mobile_content_overflow_high_floor", "source": "script_audit",
            "evidence": mobile_layout_overflow.get("evidence"),
            "points": mobile_layout_high_floor_points,
        })
    if responsive_navigation_floor_points:
        score_contributions.append({
            "cue": "responsive_navigation_medium_floor", "source": "script_audit",
            "evidence": "Responsive header hitbox overlaps were confirmed across sampled widths.",
            "points": responsive_navigation_floor_points,
        })
    return {"errors": [], "factors": normalized, "factor_points": points,
            "score_contributions": score_contributions,
            "hero_media_absence_points": hero_absence_points,
            "hero_media_status": hero_status,
            "hero_video_present": hero_video_present,
            "dated_design_floor_points": dated_design_floor_points,
            "stale_copyright_points": stale_copyright_points,
            "dated_style_corroboration_points": dated_style_corroboration_points,
            "responsive_navigation_floor_points": responsive_navigation_floor_points,
            "responsive_navigation_audit_confirmed": responsive_navigation_confirmed,
            "http_only_transport_status": http_status,
            "http_only_points": http_only_points,
            "score_before_mobile_layout_floor": score_before_mobile_layout_floor,
            "mobile_layout_overflow": mobile_layout_overflow,
            "mobile_layout_high_floor_points": mobile_layout_high_floor_points,
            "score": score, "verdict": verdict, "uncertain_factors": []}
