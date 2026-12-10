# NIM and ChatGPT paired calibration

## Goal

Measure how closely NIM agrees with ChatGPT on the same visual evidence, while separately measuring whether NIM's additional screenshot views improve the assessment. Do not tune scoring rules against a candidate and then count that same candidate as independent validation.

## Why a paired run is needed

The normal GitHub review gives ChatGPT four screenshots (desktop/mobile top and mid). NIM uses nine fresh views (those four plus desktop/mobile lower and true bottom views, and a scrolled desktop view). Differences between those scores can come from the model, the screenshots, or both. Compare the models on identical files first; then compare NIM's four-view and nine-view results to measure the added-view effect.

## Evaluation arms

1. **Same-input arm:** Freeze one validated capture set and give the exact same four screenshot files to three ChatGPT sessions and three NIM sessions. Keep the prompt version, factor definitions, and score thresholds fixed. This isolates model and response variation.
2. **Coverage arm:** Run NIM again on the same candidate with its nine-view capture set. Record changes from its four-view score, cue evidence, and verdict. This measures what the additional views reveal; it is not a direct model-only comparison with ChatGPT.
3. **Human-label arm:** Compare both arms with a current human label only when the screenshot capture represents the same website version the human reviewed. Exclude rebuilt sites and stale captures. Keep labels and reviewer notes out of the model prompts.

## Report per candidate

Record the capture fingerprint and screenshot hashes; rubric/prompt version; ChatGPT and NIM replicate scores, verdicts, and factor severities; mean and range; NIM floors and triggering evidence; final deployed score/provider; and human label when the capture is current. Report verdict agreement, mean absolute score difference, and factor-level agreement. Keep raw NIM, calibrated NIM, and the ChatGPT-led final aggregate as separate fields.

## Missing ChatGPT replicates

Skip NIM only when all three required ChatGPT replicates are valid and High. If a ChatGPT slot is missing and at least one valid ChatGPT replicate is High, any NIM replicate used to fill a missing slot has an effective minimum score of 50/Medium. Preserve and report the raw NIM score separately; the Medium floor applies only to the effective fallback replicate so a High ChatGPT replicate is not paired with a Pass NIM fallback.

## Current evidence and next cohort

The saved v9.17 Lead Finder replay reports 8/8 agreement with its stored labels. Two of those candidates (Mike's Discount Mowing and Bramwell & McKay) were later reported rebuilt, so their archived captures are stale for current-site calibration. The six still-current cases in that replay—Greenlawn, Sutton, Brownsburg, Todo Excavation, Outshine, and Mitchell—match the user's latest labels, but they are development cases because their cues were refined using feedback about this cohort. They should not be presented as a blind holdout.

Use Smiley Indianapolis as a high-severity challenge case because the user reviewed it as High and the prior NIM/ChatGPT run diverged sharply. Naturescape Lawn Care can be a paired model comparison, but its ChatGPT Medium result is not a human ground-truth label. Add a fresh, blinded holdout of current websites across Pass, borderline Medium, clear Medium, and High before changing the production rubric. Keep the existing 11-site control unchanged and require it to retain its prior agreement before accepting a calibration change.

The first recalibration run on Smiley (GitHub run #382) returned NIM 50/Medium from replicate scores 5, 0, and 5. NIM marked navigation usability failure and low contrast as absent. Review of the run's capture manifest showed that its previous lower screenshots stopped at 72% of the page and the scrolled desktop view at 54%; the footer and final sections were not included. This failure is evidence to improve capture coverage and cue specificity, not evidence that Smiley is Medium.

The follow-up run #383 added true desktop/mobile bottom screenshots and used nine NIM views. NIM still returned Pass (0/0/0) and missed the user's reported nav and dark-text-on-dark-background problems, even though the bottom screenshots visibly included problematic content and mobile clipping. Thus, adding views and prompt specificity has not yet made NIM reliably detect these Smiley cues. Keep the human High override and treat further scoring floors as unvalidated until they are checked against the existing controls and a fresh holdout.

The first run with the shared ChatGPT major-cue checklist (workflow run #47740585111) completed all three ChatGPT replicates and NIM. ChatGPT scored 80/80/55 (mean 72, Medium) and explicitly identified horizontal clipping in desktop and mobile screenshots. NIM used all nine views and its primary replicates returned 0/0/0; all three answered no for mobile clipping, horizontal scrolling, navigation failure, and low contrast. However, NIM's separate supplemental visual pass answered mobile_overflow=yes and cited mobile_top, mobile_mid, and mobile_bottom, while describing clipped navigation, image, hours, and address content. The scorer ignored that positive finding and reported Pass 0. This is a scoring integration defect, not evidence that the site had no issues. v9.19 now applies the existing Pass-to-Medium floor for repeated mobile clipping when the supplemental finding cites at least two distinct mobile views. Raw replicate scores remain separately preserved. The supplemental pass still marked text legibility none and sticky-nav overlap no, so it does not resolve the user's specific dark-text and scroll-glitch concerns. Preserve the human High label; do not count this development challenge as holdout accuracy.

The v9.19 validation rerun (workflow run #47744256247) confirmed the correction: primary NIM remained 0/0/0, the supplemental pass answered mobile_overflow=yes with evidence in mobile_top and mobile_mid, and the applied calibrated score became 50/Medium. The result retains the raw score and records the floor reason, cited views, and qualifying evidence separately. This fixes the false Pass caused by dropping contradictory supplemental evidence; it does not claim to fix the unresolved navigation-scroll glitch or dark-text legibility findings. The preserved human label remains High.

### v9.20 targeted evidence capture

NIM captures eight ordered scroll-sequence screenshots (four each for desktop and mobile) after successive wheel events, then retains those individual frames in the artifact and sends them as two labeled contact sheets to stay within NIM's request limits. It also receives 2x enlarged bottom-detail crops. Navigation cues require a visible state change or blocked content across at least two named sequence panels; two of three primary NIM replicates must identify the issue to apply the High floor. Low-contrast cues explicitly inspect the text against the pixels immediately behind it, and the supplemental pass can apply the existing Medium floor only when it rates legibility moderate/severe and cites both desktop and mobile detail crops. Raw NIM replicate scores remain separate from calibrated scores. These changes target the Smiley failure mode and must be evaluated on the fresh rerun before treating either cue as calibrated.

### v9.21 corroborated severe dated-design floor

The prior score mapping allowed a replicate to call design freshness severe (50 points) while a 0/50/50 mean still landed at Pass. The High floor now applies only when at least one NIM replicate rates design freshness severe, a second replicate rates it moderate or severe, and the independent site audit detects an old copyright footer year. An over-two-year-old displayed footer year adds the shared 15 points; when it corroborates moderate/severe dated styling, the shared scorer adds a further 20 points. The NIM consensus High floor is a separate threshold rule and is recorded independently. The result retains the raw replicate scores, records the two replicate counts and footer years, and reports the applied High-floor reason separately.

### v9.22 pervasive dated visual identity floor

ChatGPT and NIM aggregation apply a High floor of 75 when at least two of three independent replicates each identify three distinct dated visual-pattern families across at least two major page areas. The evidence records the patterns and named areas. Repeated descriptions of one pattern do not count as distinct cues, and a strong hero image does not cancel a pervasive dated visual identity.

### Shared major-cue checklist for ChatGPT and NIM

ChatGPT receives only four screenshots (desktop/mobile top and mid), so its checklist must be judged strictly from those views. NIM may use its additional lower/bottom views, but both prompts should use the same cue meanings:

1. Navigation unusable in a shown view: important labels/controls are clipped, overlapped, duplicated/garbled, or visibly outside the viewport. A normal sticky nav or small alignment flaw is not a failure; screenshots cannot establish unseen scroll behavior.
2. Text practically unreadable: strong low contrast (including dark text on dark backgrounds), obscuring imagery, or text too small/dense to read or scan. Identify the affected content and view.
3. Major mobile layout failure: important content/controls are cut off, overlap, or compress into an unusable layout. Separate real clipping from a narrow but usable column.
4. Hero absent or substantially obscured in the shown first view.
5. Large blank, broken, or visibly incomplete section, only when the screenshot itself supports a defect and capture/loading issues are not a plausible explanation.

This is a prioritization checklist, not a separate score or automatic floor. Map evidence to existing factors, count one cause once, cite the exact screenshot and user impact, and do not infer unseen content. A good hero with supporting imagery far below the captured view may support a lower-level portfolio concern, but scroll depth alone is not a High-level defect. For fair model-alignment analysis, first compare ChatGPT and NIM on the same four images; evaluate NIM's additional-view benefit separately.

### Smiley challenge-case feedback

The reviewer reports that Smiley's navigation glitches while scrolling and makes the site impossible to use, and that black text over dark backgrounds in scrolled sections makes content hard to read. The v9 NIM development rubric now asks explicitly about navigation that is visibly glitched/layered or blocks page sections, and about black/dark text on dark backgrounds in lower, bottom, and scrolled views. A navigation-usability cue must be identified by at least two of three NIM replicates to apply the High floor. Severe text legibility independently applies the High floor when the text is not practically readable; moderate text issues still need corroborating material evidence. Treat Smiley as a development challenge, not independent holdout evidence, and preserve the user's High override until a fresh NIM run shows the cue evidence and resulting score.

## Interpretation

Do not shift scores to force model agreement. First inspect which visual factors or cues explain a disagreement, check whether the screenshots show the same evidence, and then test any narrowly scoped cue change on the development cohort plus the untouched control and fresh holdout. A high ChatGPT replicate range should be reported separately from NIM disagreement; neither model should silently stand in for human adjudication.
