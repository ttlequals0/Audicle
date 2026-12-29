# Audicle UI design guide

Use this guide for new UI work and changes to existing screens. Keep Home focused on submitting articles and Feed focused on listening. Settings uses categories and progressive disclosure so configuration does not become a single long form.

## Brand reference

[Hulu's brand guide](https://www.thisishulu.com/) specifies green `#1ce783`, rich black `#040405`, and the Graphik type family. Audicle uses those colors with its own mark and Satoshi as the approved font fallback. Satoshi is not Graphik. Do not add Graphik files without a suitable webfont license.

Use flat, dark surfaces for the application. Green identifies primary actions, selected navigation, and focus. Avoid unapproved decoration: omit emojis, decorative colored dots or badges without status meaning, and gradients or glow added for effect. Do not introduce unapproved fonts, accent colors outside `tokens.json`, or icon-plus-pill styling on plain text.

## Source files

| File | Responsibility |
| --- | --- |
| [tokens.json](tokens.json) | Canonical colors, font families, and corner radii |
| [tokens.css](tokens.css) | Generated CSS variables, imported by the frontend |
| [sync_design_tokens.mjs](../scripts/sync_design_tokens.mjs) | Generates CSS and checks for drift during the production build |
| [index.css](../frontend/src/index.css) | Shared controls, typography, spacing, and responsive layouts |
| [tailwind.config.cjs](../frontend/tailwind.config.cjs) | Tailwind names mapped to the same CSS variables |
| [Settings.tsx](../frontend/src/routes/Settings.tsx) | Category membership, section summaries, and search metadata |
| [CollapsibleSection.tsx](../frontend/src/components/CollapsibleSection.tsx) | Accessible disclosure behavior and editor draft retention |

Change a token in `tokens.json`, then run `node scripts/sync_design_tokens.mjs`. The build rejects stale generated CSS. Use existing classes and semantic color utilities before adding new CSS. Do not copy hex values into components.

## Color

| Token | Value | Use |
| --- | --- | --- |
| `primary` | `#1ce783` | Primary actions, active navigation, focus, success |
| `primary_pressed` | `#16d076` | Hovered or pressed primary controls |
| `background` | `#040405` | Page canvas |
| `paper` | `#0a0a0c` | Cards and sections |
| `surface` | `#15151a` | Inputs and inset surfaces |
| `line` | `#26262e` | Dividers and quiet borders |
| `line_strong` | `#3a3a45` | Hovered cards and menu boundaries |
| `text` | `#f5f5f5` | Headings, labels, and body text |
| `text_dim`, `text_mute` | `#9a9aaa` | Secondary text and help |
| `control` | `#6b6b78` | Inactive switch thumb; never helper text |
| `danger` | `#ff5252` | Errors and destructive actions |
| `danger_hover` | `#ff7b7b` | Error text and hovered destructive actions |
| `danger_surface` | `#4a1f1f` | Error tags and destructive borders |
| `warning_text` / `warning_surface` | `#fcd67a` / `#3b2b0a` | Processing status and warning notices |

Use black text on filled green controls. Pair status colors with a readable label; color alone must not communicate success, failure, or selection. Use opacity only for disabled controls, not secondary text.

Normal text must meet the [WCAG minimum contrast ratio of 4.5:1](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html). These pairs are calculated from the token values using relative luminance, rounded to two decimal places:

| Pair | Contrast ratio |
| --- | --- |
| Primary text on page background | 18.80:1 |
| Secondary text on card background | 7.14:1 |
| Secondary text on input background | 6.57:1 |
| Black text on green action | 12.50:1 |
| Processing text on processing background | 9.79:1 |

## Typography

Use `font-sans` for headings, navigation, labels, explanations, buttons, and episode metadata. It resolves to Satoshi, then system fonts. Reserve `font-mono` for code editors and raw diagnostic values. Home, Feed, login, settings help, player controls, and notices use Satoshi throughout. The wordmark uses Satoshi at weight 700 with `-0.02em` tracking.

Satoshi loads from the single-family Fontshare URL in `frontend/index.html`; font files are not committed. A computed font-family does not prove the webfont loaded, so check for a loaded Satoshi face in `document.fonts`. If Fontshare is unreachable, the system sans fallback remains readable.

The following scale uses the default root size of 16 px. Use rem units in CSS so browser text settings still apply.

| Role | Size | Weight | Example |
| --- | --- | --- | --- |
| Home hero | 2.25 rem / 36 px | 900 | Drop a link |
| Page title | 1.5 rem / 24 px | 900 | Settings |
| Category heading | 1.25 rem / 20 px | 700 | Publishing |
| Section heading | 1 rem / 16 px | 700 | Chapters |
| Form value | 0.9375 rem / 15 px | 400 | Desktop text input |
| Body, helper, label, navigation | 0.875 rem / 14 px | 400, 500, or 700 | Section summary, field label |
| Compact action or navigation detail | 0.8125 rem / 13 px | 400 or 700 | Category description |
| Compact metadata | 0.75 rem / 12 px | 400 or 500 | Version, duration, episode source |

Touch-device form controls use at least 16 px to avoid automatic input zoom. Use sentence case for new labels. Keep acronyms, such as API, RSS, and TTS, uppercase. Display units in labels, such as "Target chapter length (seconds)". Do not use environment variable names as the only user-facing label.

## Layout and spacing

| Rule | Value |
| --- | --- |
| Home, Feed, and Setup maximum width | 42 rem / 672 px |
| Settings maximum width | 64 rem / 1024 px |
| Desktop settings navigation | 13 rem / 208 px |
| Settings column gap | 2 rem / 32 px |
| Setup step grid breakpoint | 2 columns below 640 px; 3 columns at 640 px and above |
| Mobile settings breakpoint | Below 768 px |
| Audit viewports | Desktop 1440 x 900; Mobile 390 x 844; Narrow 320 x 568; Zoom 720 x 450 (200% zoom) |
| Page side padding | 1 rem / 16 px |
| Page top padding | 1.5 rem / 24 px |
| Section horizontal padding | 1.25 rem / 20 px desktop; 1 rem / 16 px mobile |
| Related row or card gap | 0.75 rem / 12 px |
| Major group gap | 1.5 rem / 24 px |
| Numeric field maximum width (`.field-num`) | 10 rem / 160 px |
| Short dropdown maximum width (`.field-select-sm`) | 16 rem / 256 px |
| Small, medium, and large radius | 6 px / 8 px / 12 px |
| Interactive target | At least 44 px high; icon and compact buttons also at least 44 px wide |

Keep a single content column within settings categories. On smaller screens, replace the side navigation with the labeled native category selector. Allow descriptions and save feedback to wrap. Do not squeeze desktop navigation into horizontally scrolling tabs. Size numeric inputs and short fixed-option selects to fit their content rather than stretching them across the full column. Give selects with long option labels, such as the strategy selectors in Site overrides, enough width to avoid truncation on desktop.

## Components and states

| Component | Rules |
| --- | --- |
| `.btn-primary` | Filled green with black text. Use for the main action in a form. Display progress and disable the button while submitting. |
| `.btn-ghost` | Secondary action with a quiet border. Buttons, links, and upload labels share its inline-flex target. Upload labels display focus when their hidden file input is focused. |
| `.btn-danger` | Reserve for deletion or destructive changes. Explain consequences and retain existing confirmation behavior. |
| Search | Use the shared magnifying-glass icon and clear action. Clear and Escape reset the query and return focus to the input. Keep `.settings-search-status` in a single horizontal flex row when space allows. |
| `.field`, `.field-num`, `.field-select-sm`, and `.label` | Every control requires an associated label. Placeholders supplement labels. Keep focus visible and secret fields masked. Use `.field-num` for numeric values and `.field-select-sm` for short fixed-option dropdowns. |
| `.toggle` | Use a button with `role="switch"`, `aria-checked`, and a readable name. Retain the visible keyboard focus outline. |
| `.section` | Display a short heading and a one-sentence summary before expansion. Avoid repeating long instructions in the collapsed header. |
| `.card` | Use for feed or job content. Do not make a passive card look like a button. |
| Home list headers | The Books and Articles sections share one muted, collapsible header: a small `text-mute` toggle with a count, `aria-expanded`, and a rotating chevron. Separate Book metadata items with middle dots, and place upload errors directly beneath the file dropzone. |
| `.rule-card` | One bordered block per editable item in a list, including Site overrides, Feed rules, and Pronunciation corrections. Passive, with no hover state. Keep one rule per card and nest its details within the card. |
| `.feed-pill-btn` | Wrap clickable filter badges in a transparent 44-px button that contains a compact `.format-badge`, so touch targets remain at least 44 px without inflating the visible pill. |
| `ActionMenu` | Label menu triggers with text and a chevron; omit unrelated prefix glyphs. |
| `AudioPlayer` | Paint a 4-px progress rail within a 44-px `<input type="range">` touch target. Retain browser controls for voice and chime previews; use `AudioPlayer` for episodes. |
| `EpisodeArtwork` | Fall back to `/media/default.jpg` before rendering a solid tile if a per-episode cover image fails to load. |
| `Setup` and `VoicesWidget` | Use the 42-rem card width, a `Step N of M` counter over `.setup-steps`, and a bordered footer for step navigation. Hide `OpenModeBanner` and duplicate open-mode password warnings on `/setup`. Hide the `Audition sample text` box until at least one voice slot is filled. |
| `.tag` | Keep the status word visible. Processing and queued animation stops with reduced motion enabled. |
| `.save-bar` | Appears for pending generic settings or save feedback. Remains available across categories, reports the total unsaved count, and uses `surface`, `line_strong`, and a shadow to separate from scrolling cards behind it. |
| Reset to defaults | Secondary action for generic settings. It modifies the draft and still requires Save settings. Prompt resets and clearing corrections save immediately. |

Loading must say what is loading. Errors must explain the failure and offer the available recovery action. Empty search results must display the query and a way back. Use `role="alert"` for errors and `role="status"` for nonblocking results.

## Settings information architecture

| Category | Put these settings here |
| --- | --- |
| Content | Article extraction, website overrides, cleanup, prompts, and uploaded documents |
| Voice | Reference voices, speech generation, pronunciation, verification, and audio output |
| Publishing | Podcast metadata, artwork, chapters, RSS access, and episode retention |
| Services | AI provider, endpoint URLs, external request budgets, webhooks, and sidecar configuration |
| System | Admin access, login and session policies, job limits, logging, version, and diagnostics |

- Put every section in exactly one category. Add a summary that answers what the user can change there.
- Default to Content. Use `/settings?category=publishing` for a category link. Unknown categories fall back to Content.
- Search all categories regardless of the selection. Match section names, summaries, readable labels, and technical keys. Add widget control names to `WIDGET_SEARCH_TERMS`. Keep provider-dependent fields scoped to the selected provider.
- Open matching sections during search, then restore the previous disclosure state when search clears. Escape and Clear search return focus to the search input.
- Preserve drafts across category changes, collapsed sections, search, and browser Back as long as Settings remains mounted. Reloading or leaving Settings still discards unsaved drafts.
- Mount an editor when first opened; retain it when hidden. Do not load every widget merely to search its text.
- Include every runtime key in a group or dedicated widget, with a readable label and search coverage.
- Keep generic settings saves and independent widget saves distinct. Changing categories must not save anything automatically.

Follow the [WAI disclosure pattern](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/): use a button, expose `aria-expanded`, and connect it to its body with `aria-controls`. Use native navigation buttons and a native mobile selector. Do not claim tab semantics without implementing the corresponding keyboard behavior.

## Review before merging

- Verify the affected screens at Desktop (1440 x 900), Mobile (390 x 844), Narrow (320 x 568), and 200% browser zoom (720 x 450). Confirm zero horizontal overflow, overlapping actions, clipped focus, or interactive targets smaller than 44 px.
- Test keyboard navigation, visible focus, labels, search clearing, and reduced motion. Verify any new color pairing.
- Test saved, unsaved, loading, error, empty, and disabled states affected by the change. Use the real backend for screenshots.
- For settings, test edits across category changes, search, collapse, and browser history. Confirm hidden widgets retain their drafts and are absent from keyboard navigation.
- Run `npm test` and `npm run build` from `frontend/`. Verify navigation changes in a real browser across the standard viewports.
- Include comparable before and after screenshots in UI PRs. Record the viewport, data state, and limits of the verification.
