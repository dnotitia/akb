# AKB Web — Design System

### Publications language

Use **Publications** for the global navigation, Vault navigation, page titles,
and published-resource lists. Use **Publish** to create a publication,
**Published** for a currently available publication, and **Unpublish** to stop
its public access. Expired and otherwise unavailable publications retain their
specific availability labels. Refer to the URL as a **link** in copy/open actions
and access-limit explanations. Keep the `/publications` routes and API status
values unchanged. Publishing guidance starts from the document, table or file;
the directory manages existing publications across accessible Vaults.

### Vault Control

Vault Settings uses the shared AKB semantic palette and Pretendard typography:
neutral task cards, teal interaction states, and semantic destructive actions.
`.vault-control` scopes its compact layout only. Desktop density follows the
other management pages: 20px page title and 32–36px controls. Narrow workspaces
use 13px form text, 12px supporting text and 14–16px card padding. From 60rem of
available workspace, section headings use 16px, field labels use 14px, supporting
text uses 13px, and card padding grows to 20–24px to match the larger canvas.

The status header precedes sticky tabs for Details, Access, Guide and Lifecycle.
Only the selected panel is visible, always below the tabs at the same left edge.
Inactive panels stay mounted, hidden and inert so description, access and Guide
drafts survive switching without entering the keyboard or accessibility tree.
Tabs use manual keyboard activation and preserve the existing hash deep links
and browser history. A small dot with an accessible description identifies each
unsaved tab. Switching from a long panel reveals its replacement below the tabs,
without moving focus away from the selected tab; save errors reveal and focus
their owning panel. The header, tabs and selected panel share one centered 72rem
frame with fluid 16–32px page gutters. Section headings stay above their contents;
there is no permanent explanation column. Wide Details places its description
editor beside the permanent address. Access compares three native radio choices
side by side, with save feedback and member management in one footer. Guide uses
a readable preview measure and a full-width editing surface. Lifecycle groups
each action with its explanation and nearby button in two adjacent columns.
These inner layouts stack below 60rem without remounting any form. Small screens
and coarse pointers retain 44px targets. Each form saves independently;
owner checks, account verification, guide revisions, unfinished-work guards and
destructive-action confirmations remain authoritative.

### Settings Studio

Account Settings uses the shared AKB semantic palette and Pretendard typography:
neutral form groups, teal interaction states, and semantic status colors.
`.settings-studio` owns its compact layout without remapping the color tokens.
The fixed `--color-settings-preview-*` samples represent the AKB light and dark
themes within the Appearance controls, regardless of the currently active theme.

The window uses a 208px navigation column, a fluid content area, a maximum
width of 1040px, and one scrolling content region. Forms use 14–16px card padding,
13px labels and fields, 12px supporting text, and 32–36px desktop controls.
Small screens and coarse pointers retain 44px targets. Below 768px it fills the
screen and replaces the navigation column with a labelled section selector.
Loading retains the same window geometry. Existing account-proof ownership,
unfinished-work guards, explicit saves, token receipts and destructive-action
confirmations remain authoritative.

Within Agent connections and token replacement, AI-tool, connection transport, and authentication
choices use content-sized 32px pills with the same soft selected state as Vault
Settings shortcuts. Pairs can wrap their labels inside each pill in narrow
frames. Touch targets remain 44px. These remain native radio groups because they select form
values. Switching choices preserves the current credential draft and receipt.

AI connections uses three explicit stages: Choose a tool → Add AKB → Check in
that tool. Only the selected stage is visible; inactive stages and an opened
credential form stay mounted, hidden and inert so drafts and one-time secrets
survive navigation. The step bar describes navigation, not completion, and
scrolling never changes it. Navigation moves focus to the selected heading.
Tool selection comes first. Add AKB presents separate native radio groups for
connection transport and authentication. Key creation and existing-key entry
are separate choices within the key method. Each client guide states
where to act, what to do, and where the result appears. Unsupported presets
never imply that the client itself lacks a protocol capability.

A created key remains available in memory until setup is closed or the verified
account/session changes. Hide/show removes or reveals secret-bearing content;
a saved acknowledgement never destroys configuration mid-setup. Clipboard
success means copied text only. A user-confirmed result is labelled as such,
never presented as browser-verified connectivity. Existing issuance ownership,
revocation, uncertain-result and unfinished-work guards remain authoritative.
Setup and Connection keys use separate views without unmounting their state.
The key-list recovery link preserves the stable tokens route and selects key
management using `connectionView=keys`.

Help is one shared task guide available from the desktop sidebar and account
menu, including narrow screens. Its initial choices are Find a document, Write
and organise, Use AKB in an AI tool, and Solve a problem. Details use short
instructions and a real destination action. Header/back/dismissal stay visible
while the body scrolls. Moving to Settings closes Help before opening the next
modal and retains the original trigger for focus restoration. Help and setup
share symptom-based connection troubleshooting. Technical definitions stay
next to the relevant task instead of filling the initial Help screen.

### Compact Vault library

The Vault directory and individual Vault overview keep their compact, flat
library layout and use the shared AKB semantic palette in both themes: neutral
surfaces and borders, teal links and selected controls, and one orange create
action per view. `.vault-library` scopes the compact corner treatment only; it
does not override color tokens or maintain a separate palette.

The Vault directory and individual Vault overview share Publications and Members' shell-owned 16px
mobile / 24px intermediate / 32px wide gutters, 20px vertical inset and centered
80rem maximum content width. Its ready, loading and error states have no second
layer of page padding. Vault and Collection grids use available-width auto-fill
columns inside their page frame. Search takes the whole directory
width, followed by filters, result count, and the persistent grid/list switch.
Cards remain native links with independent favorite buttons and fully wrapping
names. Loading uses the same grid and toolbar geometry. Desktop density follows the
other management pages: 13px resource names, 12px metadata, 32–36px controls,
12px card padding, and 60px Collection tiles. Page identities use one shared
20px/28px semibold H1, 20px outline glyph, and 36px neutral icon box across
Vault Overview, Vault Settings, Members and both Publications scopes. The
directory H1 follows the same text scale without adding a decorative icon.
Members and Publications expose one visible H1 instead of a hidden page title
plus a second visible section title. Section headings retain their smaller scale.
Touch and narrow-screen controls retain 44px targets.

Overview gives content exploration the primary space. Its four content tabs
carry authoritative Vault inventory totals; unavailable totals retain a dash.
At 65rem of available content a 15.5rem right column holds recent document
updates and collapsed version history. Below that size both follow the directory.
The document-update list shares two columns from 42rem. Metadata wraps, the
owner is stated once, and the description has its own full-width row.

Document pages use the Reading Studio layout with the shared AKB surface,
text and teal interaction tokens in both themes. Bottom document tabs own navigation and per-view
reading positions. A continuous command header spans the document and preview columns.
The primary toolbar follows Preview/Raw → Find → saved side document (when present)
→ Copy → Edit → More. Edit is icon-only. More contains Reading settings, clipboard
fallbacks and document commands; it has no duplicate Contents or reference toggle.
Contents and References share one right navigation rail. The outline comes first;
a separated References section immediately below shows the confirmed connection
count, incoming/outgoing links, map/list views and Connection details. Reserve
reachable space for both sections when either list is long, with independent
bounded scroll rather than pushing references below the viewport. Loading/errors
never imply a zero count. Narrow frames use the same sections in one Contents
sheet. Clicking a reference closes that navigation sheet before previewing it.
Preview Back returns to the reference list and restores its invoking link; Close
returns to the source link or navigation as appropriate. Details sits beside the
byline and opens Properties / Version history tabs independently of navigation.
Author, update time and
draft/archive state sit under the document title on the reading measure. Internal document
references open a read-only right pane (a modal sheet in narrow workspaces),
with a separate Back history and explicit Keep in tabs action. References remain below Contents; previews occupy a separate read-only context
column. Map/list are exclusive views. Details
uses a separate stable dialog and does not replace that column. The header
keeps its baseline while that column changes. Search previews
retain their existing route-backed modal and draft navigation guards.
Unavailable documents keep that frame and a generic document header. A centered,
padded state explains access denial, missing links or transient failures without
exposing cached document identity or raw server messages. Offer a safe Vault
directory link on full pages, a close action in search previews, and a separate
retry. Reference panes and embedded readers use the same compact state. Short
viewports scroll the state; unfinished-work guards still protect navigation.
Tabs use a 40px bar with 12px labels on fine pointers and a 48px bar with
44px targets on coarse pointers. Header and tab-bar hairlines have 12px side
insets; tab separators stop short of the bar edges. Metadata remains below the
title and is never part of copied Markdown.
The representative title follows the stored document title in Preview, Raw,
search previews and reference panes. Rename updates that identity, never the
Markdown body or document address. A matching leading H1 can serve as the one
visible title while retaining its authored anchor; otherwise the canonical
title precedes metadata and the intact body. Different headings remain body
sections with a subordinate visual scale. Main readers expose one H1, while
reference panes use H2. Filename and path renaming do not belong in Rename.
Full-page Preview and Raw share a centered 42rem reading measure; route-backed
search previews retain their existing 52rem measure.

Find in document has a direct icon button in the reader command row. Contents
and References share the right navigation rail or its narrow-screen sheet. More owns Reading settings
and less frequent document actions. Reader preferences offer compact/standard/wide
measures, body text size, table fit and initially collapsed code. These
non-content preferences persist locally; document search terms remain in memory.
The find field has a persistent border and horizontal padding; its own focus
ring identifies text entry without changing the surrounding row geometry.
Rendered and Raw finding are separate text surfaces within the same
document search, with bounded counts, next/previous navigation and focus return.
Code language, line count, copy and fold controls live in a small block header;
widgets and search highlights never become authored Markdown. Images offer a
keyboard-accessible enlargement action with Fit, original size and zoom controls.
The outline keeps section-name search and a tooltip-labelled fold-all icon in one
compact toolbar, without a separate action row. Omit fold-all for flat outlines;
search retains ancestor context and temporarily disables hierarchy folding.
Section-link copying stays on the corresponding row. Tab drag reordering has left/right move buttons in the
open-document list; open and recently closed documents use separate list modes.
Heading controls fold only their own section, keeping nested folds independent.
Finding text or following an anchor opens the required ancestors before scrolling.
Controls are measured outside authored prose; they never enter heading text or
the serialized document. Preferences are shared across full readers, search and
reference previews, Raw views, Guides and public documents.
Footnote references have viewer-local identifiers, a keyboard/touch preview,
definition navigation and individual return links. Definitions preserve their
Markdown content through editing. Mermaid loads near the viewport, uses strict
fixed configuration and AKB theme tokens, and retains copyable source on failure.
Its diagram/source toggle and enlargement controls belong to the code-block bar.
The tab manager is a labelled, anchored popover with a compact title, underline
Open/Recently closed tabs and their counts, and one search field. Document rows
prioritize title and path, with a check and Current label for the active document.
Keep quick close visible; group side reading and order changes in a labelled
row action menu. The footer offers reopening the last closed tab when available.
Focus search on entry, support Up/Down between document targets, and return
focus after dismissal or row removal. The list alone scrolls within available
height; search and controls stay visible at narrow and short viewport sizes.
The tab close glyph retains its background-free hover treatment and visible
keyboard focus. Narrow/coarse-pointer targets retain the existing 44px treatment.

The tab context menu (right-click, long-press or Shift+F10) and list-row menu
share close, close others, close left/right, close all, side reading and reorder
actions. The list header's actions use the current tab as their reference.
Empty scopes are disabled. Menu focus is released before an editor exit guard
opens. Both menu surfaces fit the available viewport height and scroll commands
internally, preserving touch targets and keyboard access on short screens. The guard
can be cancelled without changing any tab. A close affecting the active
document commits once, only after guarded navigation succeeds. Closing the last
tab returns to its Vault and focuses the main landmark. Historical navigation
state cannot replay a consumed close operation.

A compact Undo notice remains available on the destination page. The latest
close operation keeps an in-memory, access-proof-scoped snapshot independently
of the 20-item recent history, allowing all 30 tabs to be restored with order,
active document, reading positions and the closed side pane. Never serialize
that snapshot or restore it for a changed account/access proof. Undo preserves
newly opened documents and asks the user to make room if the combined set would
exceed the tab limit. Existing editor guards retain draft/save/upload protection.

Reading sessions persist per account on this browser: up to 30 open tabs, 20
recently closed tabs, their order, version, Preview/Raw selection, independent
reading positions and one side document. Store canonical document URIs and
numeric view state, never titles, bodies or credentials. Revalidate identifiers
against the current access proof before showing restored titles or content;
background restoration uses at most four concurrent requests. Remove denied or
missing documents and offer Retry for temporary failures. Logout clears saved
reading sessions. Storage failure must leave ordinary reading usable.

The common tab menu's Read side by side, a preview's Keep side by side action, and the
open-document list's side action share one persistent read-only companion pane.
It survives primary-tab navigation; references and details temporarily cover it.
At least 56rem of available workspace and 20rem of height are needed for two
inline documents; otherwise the saved-side icon opens an explicit modal sheet.
Restoring a session or shrinking the viewport never opens that sheet automatically.
Each document keeps its own scroll position. The primary reading canvas stays
mounted while the companion or its width changes.

The context separator supports pointer drag, arrows (Shift accelerates),
Home/End, Enter and double-click reset. Escape, pointer cancellation or blur
rolls back an unfinished drag. The panel header's width menu provides a
single-pointer alternative with compact presets or split proportions. Persist
context width and split ratio as numeric preferences, clamped to actual space,
with a 26rem primary and 22rem companion minimum for inline split reading.

Unified with the **akb-platform family** (akb-platform + seahorse-mcp-agent-server):
the Dnotitia palette, Pretendard typography, soft cool-gray surfaces, rounded
corners, glass + aurora atmosphere.

This system is **centrally governed**: one token source, a shared primitive
vocabulary, and a build guard that blocks drift. Everything below resolves from
`src/index.css` — when this doc and the code disagree, the code wins, and this
doc is wrong (fix it).

---

## 1. Identity & principles

AKB is a **Swiss-minimalist developer/agent knowledge tool** (desktop web). The
interface is calm, high-contrast, and sparsely decorated; type weight, spacing,
and hairlines carry hierarchy, and color is used with discipline.

- **One brand axis**: teal primary `#004059` + a single orange accent `#e55e2c`.
  Teal is _interactive/identity_; orange is _one marquee moment per screen_.
- **Product identity is AKB — Agent Knowledgebase.** Internal app navigation
  shows the mark and AKB wordmark without a repeated subtitle. Keep the full
  product name in the Home link's accessible label and compact-rail tooltip.
  Sign-in and public pages may retain the full product subtitle as introduction.
  Document-flow pages such as Home retain a quiet footer: `© Dnotitia` left,
  `Agent Knowledgebase` right, aligned with the body gutters in both themes and
  on mobile. Floating actions clear the footer when it enters the viewport.
  Full-height Vault and Search workspaces omit the footer to preserve their
  scrolling model. Sign-in and public surfaces retain company attribution.
  Routine chrome does not display a release version or another product's name
  as AKB's identity.
- **Accessibility is a floor, not a nice-to-have**: every foreground/background
  pair clears **WCAG AA (4.5:1 text / 3:1 UI)**; AAA where it's free.
- **Tokens only**: components never hardcode a color/radius/shadow — they read
  `var(--color-*)` / Tailwind token classes. A build guard enforces it.
- **Compose, don't re-roll**: build pages from the primitive vocabulary
  (`components/ui/*`), not bespoke inline markup.
- **Light = paper-cool, dark = slate.** The two themes are authored together;
  dark is a tonal re-map, never a naive inversion. Test both.
- **One atmosphere budget per view.** The glass/aurora/elevation/micro-viz kit
  (§10–§11) is a signature used sparingly, so chrome recedes and content leads.
  Per view: at most **one** masthead brand device (`.aurora-header` wash _or_ a
  `.brand-gradient` wordmark _or_ a leading `.feat-*` tile — not stacked), **one**
  hover-lift surface (`.card-hover`), **one** micro-viz (a rail sparkline /
  composition meter, suppressed when too sparse to read), and surfaces raised at
  most **one tier** above resting (`shadow-sm` → `shadow-md`, never higher on a
  content field). Additive, AA, and dark-correct in both themes.

---

## 2. Single source of truth — `src/index.css`

All design tokens live in the Tailwind v4 `@theme { … }` block (light) with a
`.dark { … }` override. Change a token here and the whole UI re-skins, because
every surface reads `var(--color-*)`. The dark block re-tones the _same_ token
names, so a `text-link` or `bg-surface-hover` utility is correct in both modes.

### Governance — `scripts/design-check.mjs`

Runs in `npm run build` (`npm run design:check` standalone). Fails the build on:

1. **Hardcoded 6-digit hex** in component source — colors must be tokens.
2. The **`bg-foreground text-background`** slab — a pre-redesign idiom; use
   `bg-surface-2` (soft) or `bg-primary` (teal active).

Exempt: `src/index.css` (the token defs) and test/story files.

**Per-change gate:** `npm run design:check && npm run typecheck && npm run lint && npm run test`.

---

## 3. Color tokens — core ramps

| Token (`--color-…`)                     | Light                 | Dark                  | Role                                                                                                                                                                                                                                                                                                                                 |
| --------------------------------------- | --------------------- | --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `teal` / `primary`                      | `#004059`             | `#0a6f86`             | brand primary — headers, primary buttons, active fills                                                                                                                                                                                                                                                                               |
| `teal-2`                                | `#0a6f86`             | —                     | mid-teal (gradients)                                                                                                                                                                                                                                                                                                                 |
| `orange` / `accent`                     | `#e55e2c`             | `#e55e2c`             | bright accent — borders, tints, dots, glows, **decoration only on light**                                                                                                                                                                                                                                                            |
| `accent-strong` (+`-foreground` `#fff`) | `#c44a1e`             | `#c44a1e`             | accent for **white-text fills** (white-on-fill 4.83:1 AA)                                                                                                                                                                                                                                                                            |
| `spark`                                 | `#c44a1e`             | `#f0744a`             | the **fresh-token highlight** (dot + relative-time text). Split from `accent-strong` because the two have opposite dark needs: `accent-strong` stays dark so white text on a filled chip clears AA, while `spark` is used **as text on a surface** and is brightened in dark to clear AA there (6.18:1 on surface, 5.10:1 on hover). |
| `background`                            | `#f6f7f9`             | `#0b0f14`             | page canvas (cool gray)                                                                                                                                                                                                                                                                                                              |
| `surface`                               | `#ffffff`             | `#121821`             | cards, list rows, inputs                                                                                                                                                                                                                                                                                                             |
| `surface-2` / `surface-muted`           | `#ebeef2`             | `#1b2430`             | insets, code headers (alias pair)                                                                                                                                                                                                                                                                                                    |
| `foreground`                            | `#1d1d1f`             | `#e7eaef`             | body text                                                                                                                                                                                                                                                                                                                            |
| `foreground-muted`                      | `#5e6068`             | `#9aa4af`             | secondary text, coord labels                                                                                                                                                                                                                                                                                                         |
| `subtle`                                | `#767a82`             | `#828c98`             | tertiary/meta text (AA-legal: 4.54 / 4.52:1)                                                                                                                                                                                                                                                                                         |
| `border` / `border-strong`              | `#dfe3e8` / `#c8ced6` | `#26303c` / `#36424f` | hairlines / emphasis edge                                                                                                                                                                                                                                                                                                            |
| `ring`                                  | `#004059`             | `#0a6f86`             | `focus-visible` outline                                                                                                                                                                                                                                                                                                              |

> **Aliases (one role, two names — keep in sync):** `surface-muted == surface-2`,
> `destructive == danger`, `good == success`. Prefer the canonical name
> (`surface-2`, `destructive`, `success`); the twins exist for back-compat and
> are being migrated out.

---

## 4. Semantic color families

Each state is a **quad**: `base` (text/border), `-foreground` (text on a filled
chip), `-soft` (tinted banner bg), `-soft-foreground` (text on the tint). Base
values are darkened in light so they clear AA **as text**. Semantic color always
pairs with an icon or label — never color as the only signal.

| Family                 | base (L/D)            | foreground (L/D)      | soft bg (L/D)         | soft fg (L/D)         |
| ---------------------- | --------------------- | --------------------- | --------------------- | --------------------- |
| **success**            | `#1e7d4b` / `#3fb27a` | `#04200d` / `#0a1f12` | `#e7f4ec` / `#13271c` | `#176b3f` / `#7fd4a6` |
| **warning**            | `#9a5400` / `#d9912f` | `#fff` / `#0b0f14`    | `#fdf1e3` / `#2a1d0a` | `#8a4b00` / `#e8b878` |
| **info**               | `#1d627c` / `#4aa3c4` | `#fff` / `#04222e`    | `#e6f0f4` / `#0f2730` | `#19566c` / `#9ed1e2` |
| **destructive**/danger | `#c42424` / `#e06464` | `#fff` / `#0b0f14`    | `#fbeaea` / `#2a1212` | `#a81f1f` / `#f0a0a0` |

- **Filled** chip/button → `bg-{family} text-{family}-foreground`
  (`Badge` variants `destructive`, `success-solid`, `warning-solid`, `info-solid`).
  Note **dark warning uses dark text on fill** (white-on-`#d9912f` = 2.61:1, fails).
- **Soft** banner/callout → the `Alert` primitive (`bg-{family}-soft
text-{family}-soft-foreground` + a tinted border).
- **Outline** chip → `border-{family} text-{family} bg-transparent`.

---

## 5. Interaction-state tokens

Home uses the Paper + Teal surface arrangement: the complete route
canvas (including the global header and gutters) uses `surface`, not a floating white content card on
`background`. The shared full-height app sidebar uses the standard `surface`
token: white in light mode, neutral slate in dark mode. Standard text, border,
hover, focus, and teal-selected tokens apply in both expanded and collapsed states.
The common header's `paper` surface variant preserves its bottom hairline,
geometry, search and account controls; it adds no separate colored title band.
Session-verification loading uses the same route surface and 56px header height
so authentication does not flash a contrasting canvas or move that boundary.
The optional floating connection
guide uses the opaque `surface` with a restrained raised edge. Cards and updates stay on `surface`, bounded by
quiet hairlines. Teal/orange interaction semantics do not change. This
Home canvas arrangement must not recolor Settings or Vault content surfaces.

Solid tokens that replace the old `/opacity` and `color-mix` state hacks (those
mis-tint on the dark canvas). **Interactive = teal; hover = neutral lift;
selected = teal-tinted.**

| Token                                                   | Light     | Dark      | Use                                                                                                                                                   |
| ------------------------------------------------------- | --------- | --------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| `link`                                                  | `#0a6f86` | `#4aa3c4` | clickable **text** (links, row/breadcrumb hover) — `text-link` / `hover:text-link`                                                                    |
| `link-hover`                                            | `#004059` | `#8fd6ea` | link hover (darkens light, brightens dark)                                                                                                            |
| `surface-hover`                                         | `#f0f2f5` | `#1f2935` | row/list/ghost **hover** fill                                                                                                                         |
| `surface-active`                                        | `#e3e7ec` | `#26303c` | **pressed** fill                                                                                                                                      |
| `surface-selected` (+`-foreground` `#004059`/`#9fd4e6`) | `#e0eef2` | `#0f2a33` | **selected/current** row, active tab, current nav item — teal-tinted, never gray, never `bg-accent/10`                                                |
| `workspace-section`                                     | `#edf5f7` | `#11272f` | legacy teal-tinted section surface; new Vault workspaces prefer neutral `surface-2` layering plus a `TonalIcon` so teal remains an interaction signal |

Disabled state = a single value app-wide: `opacity-50` + `disabled:` semantics
(not the old four different `opacity-40/50/60/70`).

---

## 6. Color placement rules

1. **Interactive = teal, always.** Every link, link/row/breadcrumb hover, active
   nav/tab/toggle, and focus emphasis uses the teal family (`text-link` /
   `hover:text-link`, or `bg-primary` for active fills). Never `hover:text-accent`.
2. **Orange = one marquee moment per screen, fills only.** Exactly one filled
   primary CTA per view via `Button variant="accent"` (= accent-strong, 4.83:1).
   Orange may also appear as: the brand wordmark gradient, `coord-spark` eyebrow,
   tinted callout cards (`bg-accent/5 border-accent`), the hero glow, and `feat-*`
   tiles. Orange is **never** interactive text and **never** a second filled CTA.
3. **Bright `accent` `#e55e2c` = decoration only on light** (borders, 5% tints,
   dots, cluster/aurora glows, dark-mode `coord-spark`). Light orange **text**
   must use `accent-strong` (`#c44a1e`, 4.83:1) — bright orange text is 3.52:1 (fail).
4. **Selected vs hover vs pressed are distinct.** Selected = teal-tinted
   `surface-selected` (+ optional left border); hover = neutral `surface-hover`;
   pressed = `surface-active`. Selection is hue-coded, hover is lightness-coded.
5. **Semantic owns meaning, never the brand pair.** success/warning/info/
   destructive carry state and always pair color with an icon/label. Teal and
   orange are identity, not status — never use them to mean ok/error.
6. **Categories and dataviz use the `--color-cat-*` scale only** (no raw
   `hsl()`/hex islands). In operational UI, categorical color belongs on a
   compact glyph chip or micro-viz—not across a whole section header—and the
   adjacent icon/text remains the primary label.
7. **One warm accent per list row — the fresh-token spark.** A just-touched
   row (changed within ~1h, `isFresh` in `lib/utils`) may show exactly one warm
   accent: a `spark` dot + relative time. It decays as the change ages —
   never a permanent `NEW` badge — and is the only orange a list row may carry.
   Use the `spark` token (`text-spark`/`bg-spark`), **not** `accent-strong`: the
   spark renders as text on a surface, so it brightens in dark to clear AA there,
   whereas `accent-strong` must stay dark for white-on-fill. Always pair the dot
   with the timestamp text (color is never the sole signal).
   A type-tinted leading icon chip may tint by _kind_, but collapse many types to
   ~3 `cat` hues (never a rainbow) and **skip `cat-5`** so the type tint never
   competes with the spark; the glyph still carries the real distinction.
8. **Disabled = one value app-wide** (`opacity-50`).

---

## 7. Categorical / dataviz scale

A 6-step categorical scale on the **teal→orange brand arc + one neutral**,
**lightness-ramped** so categories stay separable under color-vision deficiency
(hue alone is not relied on). Used by graph clusters, `.feat-*` tiles, and
small `TonalIcon` category markers — no
off-brand competing hue. `cat-5 == accent-strong`, `cat-6 == foreground-muted`.

|           | cat-1     | cat-2     | cat-3     | cat-4     | cat-5     | cat-6     |
| --------- | --------- | --------- | --------- | --------- | --------- | --------- |
| **Light** | `#1f5a6e` | `#2f8f94` | `#4f9c7a` | `#b9791b` | `#c44a1e` | `#5e6068` |
| **Dark**  | `#4aa6bd` | `#45c2c6` | `#63d29f` | `#e3a13f` | `#f0744a` | `#9aa4af` |

Floors: ≥3:1 ring/stroke contrast on the canvas; tile **fills** put white text on
the darker stop. Light/dark is handled by the token layer, not per-component math.

**Micro-viz reads as texture, not instrumentation.** An in-row / in-rail micro-viz
has no axis and no legend — exact numbers live in the `title` tooltip and the
adjacent counts; the bar/spark carries only shape. A composition bar shows
proportion (`cat-1`/`cat-3`/`cat-4` = doc/table/file) over a faint full-width
`surface-muted` track, drawn even when empty so the column always reserves its
width. A rail sparkline is **one per rail**, built from data already in state (no
extra fetch): teal (`primary`) bars with the most-recent active day tipped
`accent`, and **suppressed when too sparse to read as a shape** so a quiet account
never shows a row of dead bars. Micro-viz is decoration — `aria-hidden` bars plus
an `sr-only` summary, never the only signal.

---

## 8. Typography

| Family                                        | Var                              | Used for                                                 |
| --------------------------------------------- | -------------------------------- | -------------------------------------------------------- |
| **Pretendard Variable** (bundled npm webfont) | `--font-sans` / `--font-display` | all UI, headings, masthead                               |
| **JetBrains Mono Variable**                   | `--font-mono`                    | code/secrets, `akb://` URIs, ids/hashes, tabular figures |

- **Body = `text-sm` (14px).** Headings via `font-display` (Pretendard 600/700,
  tight tracking, `text-foreground` — not pure black). Weights: **400 / 500 /
  600 / 700**.
- **Compact workspace UI = `text-ui` (13px / 20px).** Vault Overview and its
  administration ledgers use this step for names, labels and short descriptions,
  with 14px section titles and 12px metadata. Search result copy stays 14px and
  document prose stays 16px. The `--text-ui` token is registered as a font-size
  group in `cn` so foreground colors and primitive overrides remain independent.
  Compact administration controls are 32px on wide, fine-pointer screens and
  at least 44px on narrow or coarse-pointer screens. Icon controls opt into
  their square size explicitly; a text button must retain its natural width.
  Compact controls do not imply compressed page margins: Overview, Members and
  Publications share shell-owned 16px mobile / 24px intermediate / 32px wide
  route gutters and the same centred `max-w-7xl` frame, including loading/error
  states, with no duplicate page padding. Vault Settings retains the focused
  72rem task frame described in Vault Control. Keep 16px between ledger title
  dividers and panels, 16px narrow / 20px roomy form insets, and compact 10px
  desktop / 12px narrow roster rows; actions wrap with the actual container.
- **Numbers in tables/lists/stats: `tabular-nums`** (prevents async jitter), in
  Pretendard — not monospace, and **not zero-padded** (`1`, not `01`).
- **Mono is for technical refs, not display names.** Code/secrets, `akb://`
  URIs, doc ids, and commit hashes read `font-mono`. A vault/collection **name**
  is a human display name — it reads sans (Pretendard) like the H1, breadcrumb,
  and tree, so it never flips between mono and sans across surfaces. (The one
  exception: a delete-to-confirm input whose target string must be typed
  _exactly_ may render that string mono.)
- **Retired the legacy "§ coordinate" terminal/newspaper layer.** No `§` glyphs,
  no all-caps section eyebrows, no wide letter-tracking, no editorial `word.`
  mastheads (a lone colored period / italic colored last word). Section labels
  are **normal-case Pretendard** (Sentence case) via `.coord*` / `<Eyebrow>`;
  page heroes are a calm `PageHeader` (title + friendly subtitle). `.coord`
  (muted, 11px), `.coord-ink` (foreground, 12px), `.coord-spark` (muted — orange
  no longer rides the eyebrow). **Casing comes from the source string** — write
  `At a glance`, not `§ AT A GLANCE`. Keep **monospace strictly for real
  code/secrets** (wrap in `CodeSnippet`) — not for labels, paths, dates, or
  counts. `.toUpperCase()` on user/dynamic copy stays banned.
- _Roadmap:_ a paired `--text-*` scale is being introduced to fold the ~140
  arbitrary `text-[Npx]` onto named steps; until then match the nearest existing
  size and avoid new arbitrary pixels.

---

## 9. Spacing & layout rhythm

- **Spacing = Tailwind's 4px ramp** (no custom `--spacing` token — the absence is
  deliberate). Section gaps `gap-y-10`, card padding `p-4`, list row `py-3`,
  dense row `py-1.5`.
- **Application shell**: on desktop the full-height, fixed app sidebar owns
  the AKB logo and wordmark. The right-side header spans only the working
  area; its right-aligned Search and account controls stay stable when the rail
  changes density. The desktop header's left side holds a compact 14px current
  page label on ordinary routes. Named Vault routes instead show the Vault /
  current-page breadcrumb; resources use the resolved Vault / Collection /
  human-title trail. Breadcrumbs remain location-only: the Vault crumb opens
  Overview and the current page or human title is passive text. On the Vault root,
  show only its name as the current-page link, without an Overview label or slash.
  Breadcrumbs contain no page-menu chevron, Navigate button or destination
  dropdown. Overview exposes Graph, Publications, Members and Settings as always-visible
  native links alongside Guide. Members owns the verified member count.
  On those four task pages, the parent Vault link becomes a quiet teal
  `ArrowLeft / Vault name` return affordance, followed by the passive current
  page label. Its entire 44px-high target returns to that Vault's canonical root,
  including on direct visits; it does not replay arbitrary browser history.
  Hover/focus reveals `Back to {Vault name}`. Keep native modified clicks,
  keyboard focus and the workspace's unsaved-change guards. This replaces the
  parent link's Box glyph rather than adding another button or navigation row.
  The context panel's human Vault name opens its Vault switcher; do not add
  an Overview row. The location breadcrumb and the current Vault's picker link
  retain navigation to its canonical root. The Vault crumb remains a location-based return affordance. Do not add
  another scoped Search entry beside the global search control. An
  ordinary page label is preceded by a quiet 16px Lucide page icon, matching its sidebar entry;
  the adjacent text supplies its accessible name, so the glyph is decorative. It is
  location chrome, not another H1 or a card. Long names truncate without
  displacing account actions. Resource readers and focused Vault tasks add no
  section-navigation row. Every named Vault route keeps the same context panel,
  including its content explorer, so switching tasks does not replace navigation.
  All named Vault pages share `VaultBreadcrumb` with resource readers: one leading
  Box when the page-title row already has the parent-return icon. Standalone
  focused breadcrumbs may use their Vault-parent return glyph when no title
  return control precedes them. Keep
  text-only path and current label, matching separators, spacing and emphasis.
  Ordinary Vault sections do not repeat their tab icon in the trail; only
  Document / File / Table titles have a trailing kind marker, including loading
  fallbacks. Standalone Home and Search retain their page icon.
  Mobile keeps the logo and a compact location row below the app header.
  Named Vault routes put one parent-return icon beside the title. Resource,
  search and management pages return to the current Vault's canonical Overview;
  Overview (including a selected Collection) returns to `/vault`. The directory
  has no parent-return icon. This predictable hierarchy also works on direct
  visits and does not replay arbitrary browser history. The tooltip and
  accessible name identify the destination; native modified clicks, unsaved
  change confirmation and destination focus remain intact. The navigation
  opener/collapse controls belong to the context boundary/panel.
  All desktop routes use a 20px header inset after the last navigation rail,
  independent of their content gutters. Home keeps its generous body
  inset without shifting the location label. Account Settings opens above the
  current workspace, leaving its location label unchanged. Section names, icons,
  and permission fallback share one contract inside the dialog.
  The expanded rail uses a single-line AKB wordmark beside the mark without changing
  its 56px header or the logo's fixed anchor. Loading uses the same lockup.
  A collapsed rail retains the logo symbol and a Home link with the full product
  name in its accessible label and keyboard/pointer tooltip. Mobile retains its full-width header with the AKB mark/wordmark and compact
  navigation, without the long product subtitle. Between `sm` and `lg`, Search
  can shrink within the remaining header width; the account control must remain
  fully inside the viewport. Desktop Search keeps its 256px width and the
  neutral `Search knowledge…` label on every route, with `Search knowledge` as
  its accessible name when narrow layouts show only the search glyph. Show the
  current Vault and scope selector only inside the opened search modal; named
  Vault routes still default to searching that Vault. The global row in Vault
  workspaces uses the opaque `surface` token (white in light mode, slate in dark);
  the context panel uses `navigation`. Keep the global header's bottom
  hairline visible on every Vault route, including the unselected Vault index;
  preserve the 56px header and full-height navigation rail alignment. The
  focused context header contains only the panel-collapse control and Vault
  picker; the page-title row owns the parent-return icon, and the Overview
  summary owns scoped task discovery.
  Home instead uses the common header's `paper`
  variant to continue its `surface` canvas. Full Search routes also use `paper`.
  They retain the common page identity,
  global quick-search trigger and profile; their editable query belongs to the
  page command row below. Legacy Account Settings deep links use Home behind
  the dialog, with a `paper` header (including session verification). The dialog's
  title, navigation and content share `surface`, without a gray title band. Other workspace routes retain their
  existing treatment. Global tools share 36px controls and small
  token radii. The account trigger is a quiet avatar/name/chevron disclosure,
  not a raised outlined card; keep the name from `sm`, with full identity in the
  accessible name, tooltip and open menu. Do not add unrelated shortcut buttons.
  In a Vault header narrower than 44rem of actual available width, including
  zoomed layouts, keep the account avatar and hide its repeated name/chevron
  before sacrificing the resource location. Its full accessible name, title
  and opened account menu remain unchanged; ordinary widths keep the name.
  Loading chrome reserves the same rail width as the destination route.
  From `lg`, a compact passive `N indexing` badge immediately left of Search
  reports pending search chunks across accessible Vaults. It is not a button and
  disappears when no fresh positive count is known; it reserves no idle slot.
  Do not add a status panel, profile-menu entry, or shrink the profile for it.
  Sum only fresh `search_index.pending` counts: retries are already included,
  abandoned is not subtracted, and metadata, File, and revision work stay separate.
  If some indexing counts are unavailable, show the known subtotal as `N+ indexing`
  with a title and screen-reader explanation; absence is not an all-clear claim.
  Versioned paused/unknown stages and stale observations do not contribute.
  Legacy pending counts remain usable without a declared worker mode. No
  system-wide `/health` or `/stats` data enters this surface.
  The sidebar is a 13rem labelled entry rail on ordinary routes and
  can be collapsed to a persistent 3.5rem icon rail with an explicitly labelled
  toggle. The ordinary-route choice is remembered locally. Entering the Vault
  workspace from another route starts a 3.5rem icon-only rail beside one Vault
  context panel. Keep accessible names and hover/focus tooltips without visible
  text beneath compact icons. A manual expansion
  lasts throughout that continuous Vault visit, including section and Back/Forward navigation.
  Leaving restores the ordinary-route preference; re-entry starts compact.
  Route boundaries—not link click order—own this behavior. Logo, primary and
  support glyphs retain fixed horizontal/vertical anchors when labels collapse;
  mobile keeps the same Home/Vault entry points as compact header controls
  instead of reserving sidebar width. Standard route content uses equal
  responsive gutters after the sidebar; at the `2xl` tier both sides retain the
  9rem action gutter aligned with the trailing edge of global Search. Collapsing
  the sidebar changes available canvas width, never the content inset. Page mastheads
  span that available width; their working content is constrained by
  `<PageShell>` (`narrow` / `compact` / `wide` / `full`) according to reading
  and task density. The Vault workspace remains full-bleed with one resizable
  context panel and its own content-width rules. The root reserves a
  stable scrollbar gutter for document-flow routes so the shared app bar does
  not shift when scrolling appears. Viewport-locked Vault routes disable that
  root gutter because their panes own scrolling; this avoids a duplicate dead
  strip beside the rightmost rail.
- **Control heights**: `h-8` (32, dense rails) · `h-9` (36, default) · `h-10`
  (40, inputs) · `h-11` (44, hero CTA). Keep tappable controls ≥ 36px.
- **Focused Vault navigation**: preserve the existing AKB palette, Pretendard,
  tokens and shared primitives. One context panel is 256px by default and
  resizes from 224px to 360px; its separator supports pointer and keyboard
  resizing. Both directory and collection panels share a 56px identity row,
  8px content insets, 13px labels, and 36px desktop / 44px narrow or touch
  controls. Below identity, both panels use the previous Collection grammar:
  a labelled management row (Vaults / Collections) with filter and plus at the
  right, followed by a separate full-width search row, then optional filters,
  active scope and the scrolling list. The management row is 40px desktop /
  48px narrow or coarse, with controls centred and a quiet bottom hairline.
  Search fills panel width minus its 8px side insets, including at the 224px
  minimum. Its decorative search glyph stays visible; query clearing occupies
  real space inside the input. Management buttons have independent hover/focus
  feedback outside the search border and never spill into an isolated row.
  Directory identity says Knowledge while its management label says Vaults,
  avoiding a repeated Vaults heading. Collection identity retains the Vault
  picker. Collection refresh remains a quiet action below the scrolling list;
  retain mutation-driven invalidation, read retries and existing filter state.
  a compact ChevronLeft immediately before Collections returns to `/vault` and
  reveals the Vault directory sidebar, focusing its search on desktop and
  narrow screens. Keep it distinct from the title's contextual parent action;
  preserve native modified links and unsaved-change confirmation.
  The workspace rail, Collection management row and reader command row share
  a 40px fine-pointer / 48px coarse-pointer baseline. Entering a document must
  not change navigation height. Their bottom hairlines meet below the 56px
  identity/title row. A narrow or multiline reader may grow naturally instead
  of clipping controls or text to force alignment.
  Both identity rows keep one icon-only ChevronsLeft collapse button at the
  right edge. The named row starts with the human Vault name and chevron as one
  switcher button. Collapse belongs inside the panel it controls. The page-title
  row instead has one ChevronLeft native link to the current Vault overview
  from its resources and management pages, and to `/vault` from the overview,
  using the normal navigation guard and native modifier clicks. It is absent
  on `/vault` itself. The Collections management row's separate leading icon
  opens the Vault directory panel. Do not add a separate Vaults text row or
  top-level ellipsis menu. Give the name the
  remaining width and allow two 20px lines inside its 44px control. The full name
  area, including the chevron, opens the picker.
  Bound only genuinely long names and expose their complete value in the
  focus/pointer tooltip, accessible name and opened list.
  The `/vault` directory keeps this same context panel with a compact searchable
  Vault list, Favorites first, role filters and progressive reveal. Selecting a
  Vault replaces the list in place with its Collection explorer; it never adds
  another permanent panel. The title's leading back icon returns to the
  contextual parent; its destination is predictable, independent of browser
  entry history.
  The index panel opens independently of a saved collapsed Collection preference.
  Global desktop and mobile Vaults icons remain native links to `/vault`, the
  full directory and first-selection page. Inside a named Vault, the contextual
  switcher opens a searchable nonmodal popover below its invoking control. Let collision
  handling keep the complete popover inside the viewport, without a centered
  dialog or dimmed backdrop.
  The full directory remains reachable from every route through the global Vaults
  link. The contextual popover lists Favorites first, with full names, a non-color current
  indicator, loading/error/retry/empty states and Create vault. Search stays
  available even for short lists; resolve favorites against current accessible
  Vaults and retain a legible current identity while filtering. Restore the
  existing All / Owned / Can edit role filters and their saved scope alongside
  name search. Show the active scope even when its filter disclosure is closed,
  and let Reset filters clear both scope and search.
  Keep the picker compact: 13px text, 36px minimum desktop rows and 8px row
  insets; narrow/coarse-pointer controls retain 44px targets. Cap its height at
  28rem or the available viewport space. Accessible Vaults occupy the first and
  only scroll region. In the unfiltered picker, place Recent collections below
  that list as a secondary disclosure, collapsed on each fresh opening.
  Show up to three actually visited collections in the current accessible Vault;
  reduce that number on short screens to reserve space for Vault switching,
  omitting the secondary disclosure when none fit. If the fixed controls plus
  one Vault cannot fit, use one outer scroll area so no action is clipped.
  Bound each recent path to two lines, exposing its full value through the native
  link's accessible name and focus/pointer tooltip. Selecting a collection is a native deep
  link. History is browser-local and account-scoped, recorded only after current
  tree/access validation. Hide it during Vault search or role filtering and when
  Vault access is unverified, so it never looks like a matching Vault result.
  Do not add a second scrollbar to Recent. Keep its disclosure and the directory /
  create footer available below the main list without moving the first Vault row.
  Use native disclosure buttons and destination links, with Tab and Escape focus
  behavior following the [WAI navigation disclosure guidance](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/examples/disclosure-navigation/).
  Below it, use the same management row and full-width search as the directory;
  writable Vaults retain a quiet plus-icon creation menu beside the filter.
  Name controls accessibly and supply tooltips. Do not add a permanent Content
  heading, full-width New content action, or separate Overview row.
  Collections use native disclosure buttons and resource
  links with normal Tab order; do not imply an ARIA tree without its complete
  keyboard behavior. Secondary filters open on demand, while active filter
  summaries remain visible when closed. Pinned shortcuts in this panel are
  scoped to the current accessible Vault and account.
  Collection overflow offers reader-accessible Explore from here. This changes
  only the explorer root, without navigation, a document leave prompt or a new
  request. Below search, one compact context row shows the current Collection
  and an icon-only immediate-parent return; its path menu exposes the full
  path, verified ancestors and All collections. Omit the repeated root node
  and start its children at zero indentation. Preserve real node/group keys,
  mixed-resource grouping and progressive limits. On return, focus the child
  just left when visible; otherwise keep focus on the context return control.
  Name, kind and document-state filters survive moving up; clear the older
  Collection-search boundary so it cannot trap the parent view. Reset filters
  clears search filters while retaining the exploration root. Scope-picker
  choices remain within that root, and creation uses that verified writable
  Collection. Reserved/unavailable roots offer no misleading root-create action.
  Opening a document, file or table reveals its ancestors without automatically
  setting a Collection search filter or hiding sibling Collections. Collection
  search boundaries are chosen explicitly. Reading-mode, revision and edit
  changes keep exploration intact. A new
  resource outside the root lifts the sidebar to their closest common
  Collection, or the full list; resolve its owner from the browse tree even
  when that snapshot arrives after navigation. Missing roots remain explicitly
  unavailable with parent/all returns instead of silently broadening. Refresh
  never steals focus. This temporary root resets on Vault or account changes.
  Graph, Public links, Members and Settings are native destinations in the
  Overview summary; Activity remains reachable through Full commit log. Keep
  this task discovery out of the location header. Use real scoped links,
  preserve modified clicks and unsaved-change guards. Escape restores the
  invoking popover/menu control; accepted
  navigation closes the covering panel and keeps focus on a visible destination.
  The panel persists across Vault task routes and can be hidden with its own
  identity-row collapse button or the shared keyboard shortcut. A closed panel
  leaves a normal-flow 36px fine-pointer / 44px touch boundary strip with one
  ChevronsRight opener. Reserve its width so it never obscures content; keep
  the opener out of the page-title row. On mobile or when the content
  area would become too narrow, reveal the same navigation as a nonmodal
  disclosure with an accessible name, expanded state and controlled panel ID.
  Let Tab leave naturally, dismiss on Escape or backdrop activation, and restore
  focus to the visible boundary opener when dismissed. A label tooltip must not consume
  the only Escape needed to dismiss the panel; interactive pickers, menus and
  dialogs keep their own Escape priority. Do not add a second permanent
  Vault column or a competing creation action.
- **Long explorer document titles**: retain compact, stable rows at rest. Only
  an actually overflowing title may reveal on its existing link's hover or
  keyboard focus: wait briefly, travel once at reading speed and hold at the end.
  Keep resource icons, identifiers, actions and neighboring rows stationary.
  Reset on departure, Escape, hidden content or a modal. Never autoplay or loop
  the whole list. Full text remains available without animation; reduced-motion
  and coarse-pointer users get a static disclosure, without intercepting native
  document navigation or adding a Tab stop. Follow
  [WAI interaction-motion guidance](https://www.w3.org/WAI/WCAG22/Understanding/animation-from-interactions.html)
  and keep hover/focus disclosures dismissible, hoverable and persistent.
- **Vault directory cards**: use the shared AKB semantic palette and a flat,
  compact card with the existing Box glyph. Auto-fill columns follow the actual
  directory width, with 12px gaps and a 104px minimum card height. Names wrap in
  full; descriptions occupy one line. Read only and Archived stay visible when
  applicable. Avoid simulated depth, metal, routine ownership labels, and
  repeated Open vault footers. Each native link is named by its heading; its
  independent 32px favorite button (44px for touch/narrow screens) follows in DOM and keyboard order. Preserve
  semantic lists without an ARIA grid. The grid/list switch has pressed state,
  accessible labels and tooltips, and remembers the chosen view even as the
  search/filter/reveal state changes. A failed storage write is harmless. List
  view uses compact divided rows, and loading mirrors both layouts.

- **Workspace personal navigation**: Home, Search, then Vaults remain fixed below the
  logo. Expanded navigation places at most five favorite Vault shortcuts beneath
  Vaults under a visible Favorites label, with explicit Show more/less and an independent section disclosure beside Favorites. The Vaults row opens the full directory; it does not collapse favorites.
  Only the personal lists scroll; compact mode keeps the three primary icons
  with accessible names and hover/focus tooltips, without visible text. Vaults
  opens the `/vault` directory; the contextual switcher and its View all vaults
  link keep Vault switching distinct from global navigation.
  Rows use the shared Box glyph and human name, not counts or role badges.
  The selected child owns the strong highlight; its parent must not compete.
  Overflow offers Remove from favorites and restores focus to the disclosure
  or Vaults link. Favorites are browser-local, account-keyed stable Vault IDs,
  synchronized across mounted consumers and tabs, and resolved through current
  accessible Vault data. Legacy unowned favorites remain stored but are not
  automatically assigned to an account. An explicit import confirmation lists
  accessible legacy favorites and merges them without replacing current pins.
  Recently viewed, Drafts, and Pinned follow as initially collapsed sections,
  each previewing three items with Show more/less. Empty sections disappear.
  They store browser-local account-specific metadata; recent/pinned rows expose
  removal, never resource deletion. Draft rows route through the existing
  recovery flow: new drafts open the composer, edit drafts open the editor.
  Draft recovery uses the editor's 24-hour boundary or an earlier server-provided
  attachment expiry. Neither list previews draft bodies or adopts unowned legacy drafts.
  Document Pin and Watch share the resource overflow, but Pin never implies a notification subscription.
  Collection Pin belongs in its overflow; following it reveals the collection
  tree and focuses the target, without overwriting the normal tree preference.
  Pins use canonical paths under the current API contract and can become stale
  after moves; removal only changes the personal shortcut. Notifications have
  one entry point in the header bell, whose View all action opens the existing
  full ledger; do not duplicate it with a sidebar Inbox item.
  Help, then Settings sit below the independent scroll region. AI connections
  belongs inside Settings; do not duplicate it as a permanent sidebar link.
  Settings is a bottom fixed button opening the global account-settings dialog,
  not a selected page link. Compact mode keeps a labelled icon and tooltip.
  Closing settings restores the invoking control and the unchanged workspace.
  Help explains Vaults, pinning, drafts, watching, and search, and is a
  keyboard-dismissable dialog, not an invented external documentation link.
- **Borders are structural** — most surfaces are defined by 1px `border` hairlines
  plus a soft shadow, not heavy fills. `divide-y divide-border` for list rows.
- **Home working set**: Home is a personal starting point, not an operations
  dashboard or second search page. Keep the application shell's symmetric
  gutters and full-width global header. Begin with one cardless inventory
  summary without a visible heading, then Recently viewed or Your vaults when no
  history exists. Its accessible description explains that totals cover Vaults
  the user can access. The summary
  uses a compact cardless ledger, capped at 42rem rather than stretched across
  the page. Each metric places a 16px resource icon and 14px label above a neutral
  20px tabular value. Reuse the explorer's Box / FileText / Table2 / Paperclip
  vocabulary and document / table / file categorical tones; color is decorative,
  never the only label. Quiet vertical separators group four desktop columns or
  two mobile columns. No fills, shadows, hover effects or invented count links.
  Skeletons retain this geometry; long counts and enlarged labels may wrap.
  Do not aggregate the four preview cards, count table rows, or add Collections.
  One authenticated count-only snapshot owns totals; missing values remain `—`
  with one quiet availability explanation. Older servers retain the verified
  directory's Vault count only. A verified empty workspace shows only zero Vaults.
  Foreground identity proof gates both directory and totals, which load in parallel
  even for unchanged local accounts: the server independently scopes the count-only
  snapshot. A verified directory's Vault count can appear while resource counts
  are pending. Skeletons apply per missing metric; one live loading status must
  not hide ready values from assistive technology. Directory completion must not
  restart the summary request. No private totals persist in browser storage or
  remain visible while an identity/access refresh is pending or has failed.
  Leave 24px before the first section without double section padding. Home has an
  `sr-only` H1, not a duplicate visible title or generic orientation sentence.
  View all vaults owns navigation without repeating its count; indexing remains in the global
  header and Vault context, not duplicated in the Home masthead or a stats rail.
  Recently viewed and Your vaults each span the full working width above the
  lower updates/context grid. Their independent cards use four columns only
  from `xl`, two from `sm`, and one on small screens, with 12px card gaps and
  28–32px between sections. DOM, visual, and keyboard reading order agree at
  every breakpoint. Cardless sentence-case H2 anchors, neutral hairlines, and
  a 12px gap before bounded content give all sections the same hierarchy.
  Recently viewed is explicitly browser-local, account-scoped view history—not
  saved drafts or editing progress. Show at most four currently accessible
  destinations, two-line titles, Vault/Collection context, and labelled Viewed
  times. A single destination uses a compact full-width row with trailing time
  on desktop, rather than leaving empty grid columns. Multiple destinations
  retain independent cards. Do not allocate an empty history card when no valid history exists.
  Your vaults is a strict four-card favorite-first preview; even a large favorite
  set must use View all for the directory. On unpin, restore focus to the same
  favorite control or the stable View all link if the card leaves the preview.
  Cards use content-sized height, not a fixed minimum. They prioritize the human name and actual two-line description. Do not fill
  absent descriptions with repeated generic text. Show readable Documents /
  Tables / Files labels only for provided numeric counts; absent is not zero.
  Read only and Archived communicate actionable restrictions without repeating
  the full administrative role hierarchy. Favorite controls stay visible.
  A first-time user with no Vaults gets one explanatory empty state and the
  existing Create a vault dialog, with an invitation alternative for joining
  a team. Never auto-open the dialog or present access errors as empty state.
  Recent updates and Watched documents appear as two equal independent columns
  from `xl`, stacking on smaller screens. Each owns its server scope, pagination,
  errors, and empty state; do not make users switch tabs. A watched document may
  also appear in the all-document ledger, so preview IDs include scope.
  Update-row titles open a labelled preview, while a separate always-visible
  Open in vault link opens the same document with full Vault navigation (never
  a nested link). The preview's promotion button uses the same Open in vault
  vocabulary and preserves the current reading mode. Recently viewed retains
  its direct full-page destination.
  Rows prioritize a
  two-line title, location, explicitly labelled update time, optional author,
  and a short content excerpt—not an invented summary of the change. Existing
  document previews, authorization, compatibility notices, and inbox read state
  remain unchanged.
  Connection setup has one Home-only bottom-right invitation, not a top notice,
  section-header action, or content sidebar. A verified empty PAT list, available
  setup and at least one Vault may introduce a 304px panel once per account/browser
  on large, tall viewports. Its X minimizes to a 44px labelled Connect an agent
  button. Small/short viewports and existing/dismissed/unknown states keep only
  that button. Both entries open the existing setup directly; no intermediate
  menu, automatic modal, repeating toast, orange banner or fabricated progress.
  Use opaque surface, border-strong, radius-md, shadow-md, a small plug glyph and
  teal action. Render the floating region in a body portal so animated route
  containers cannot anchor it to the page bottom. Position 24px from bottom/right
  (16px on mobile), respecting safe areas. When the app footer enters the viewport,
  lift the invitation above its top edge by the same gap, and return to the
  viewport anchor when the footer leaves. Re-measure after body/footer resizing.
  Reserve compact-only bottom clearance;
  collapse/hide if focused content would be obscured. Page-landmark focus is not
  a hidden control and must not suppress the launcher. Shared Dialog ownership
  suspends the invitation even under
  transparent modal overlays. Closing setup restores launcher focus without
  stealing it from another modal or navigation. Token
  presence suppresses the initial hint without claiming a working connection. OAuth
  users do not necessarily need a PAT. The guide explains optional AI-tool use, not mandatory account
  completion. Avoid token totals, progress fractions, or claims of a healthy
  agent based on PAT use. Lookup
  failure must not claim incomplete setup. Presentation memory is account-scoped and
  storage-failure tolerant, with focus transferred to the replacement control
  or heading. Keep a quiet route to connection settings when the guide is absent.
  Do not fill the rail with duplicate access/index statistics. Existing
  Quickstart and connection settings retain token and OAuth flows.
  Both entry points compose the same `ConnectionSetup`: choose a tool, use a
  supported authentication method, configure, and try a read-only request.
  Never interpolate token prefixes into copyable configuration. Explicitly
  entered saved secrets and new secrets live in component memory only. Token
  management is a separate divided ledger; token last-use is not live agent
  health. No auto-mint, required tutorial, fabricated connection check, or
  company-specific example Vaults. Copy failures provide manual-copy recovery.
  Loading, error, empty, and populated states stay distinct; optional metrics
  and connection failures never block document or Vault navigation.
- **Vault workspace density**: the focused context panel begins beside the AKB
  logo at viewport top; its `h-14` identity row aligns with the app header.
  The borderless Vault identity uses the semibold human name and chevron as
  one picker button with visible hover and keyboard-focus states.
  Do not style it as an outlined form field or truncate ordinary names to one
  short line. The breadcrumb and picker destinations retain the Vault root;
  the global Vaults icon keeps its directory destination. Collapse and expand
  controls use quiet directional chevrons, with the same names and hit areas.
  The content explorer sits directly below the identity row. No new API is
  needed for switching. The app header begins after the visible context panel
  and tracks its width, including the small closed-panel strip. A captured drag retains its layout mode
  until release. The focusable separator exposes bounds,
  current width and controlled pane; arrows resize, Shift accelerates, Home/End
  reach bounds and double-click restores default. Pointer cancel/lost capture,
  blur and unmount restore cursor/selection. Mobile drawers remain fixed-width. The
  resource command row remains below it; desktop reading controls remain `h-8`.
  Overview, Search, Activity, File and Table readers share the same location-only
  breadcrumb as documents and focused tasks. Overview shows only the Vault name;
  other routes append their current page or resolved resource trail. No second
  navigation row consumes working height; scoped destinations are available in
  the Overview summary and its Full commit log link.
  The global header owns the only quick-search entry point; do not duplicate
  it as a field, button, or Search destination in the Overview links. Named Vault
  routes default to that Vault each time the dialog opens; Home, account Settings,
  the Vault index and the creation route default to all accessible Vaults.
  A shared scope control sits inside the modal and full-page query fields.
  Selected Vaults use at most two compact removable Box/name chips (12px labels
  and glyphs) and selected-surface tokens. A chevron / operable `+N` disclosure
  opens a bounded multi-select panel populated from
  `/my/vaults`, with a dedicated name filter, checkmarks and Current vault label.
  Multiple selections mean any selected Vault (OR). Empty selection means All
  accessible vaults, never zero Vaults. All selected names remain visible in full
  and removable in that panel, even if directory refresh fails. Above 30rem of
  actual input width, scope occupies at most 45% on the same row as the query.
  Narrow fields use one scope row followed by the query; never grow a chip shelf
  or squeeze the editable input. Keep 36px removal controls and accessible names.
  Changing scope never navigates away from the launching workspace. Keep
  the same multiple-Vault semantics in quick search and the full Search page.
  Fetch the directory when opening search, share that proof with recent-document
  history, and keep loading, empty, filtered-empty and retry states distinct.
  Directory failures must not discard the query or silently broaden its scope.
  It wraps above the input on narrow screens, keeping the query usable and the
  complete name accessible. Manual scope changes preserve the query and content
  filter, invalidate old results, and update recent history to match the scope.
  Never broaden a search automatically: an empty scoped result offers an explicit
  `Search all vaults instead` action. Changes to the account or route Vault reset
  transient search state. `Continue in search page` carries the selected scope,
  query and resource kind to the existing full search route. Document results keep
  the preview-and-return flow; the app-level resource navigation guard protects
  unsaved edits for both scoped and all-Vault results.
  Both the Vault picker and Vault breadcrumb return to Overview, including when
  reselecting the current Vault. Links preserve browser new-tab behavior and
  existing unsaved-edit guards. The same context panel and its stored
  visibility/width remain available on all named Vault routes. Previews add no
  separate page navigation; their launching workspace stays inactive until dismissal.
  The current page label never becomes a menu. Direct links and trailing slashes
  retain the same navigation structure without changing its saved visibility or
  width. Header offsets and temporary disclosure decisions measure only the
  navigation actually present. The explicit navigator shortcut toggles the same
  context panel on every Vault route. No Collections menu duplicates Vault
  destinations. If the chosen width leaves too little space for
  search/indexing/account controls plus a readable trail, the complete Vault
  navigator temporarily uses a covering disclosure. Its boundary opener reveals
  it, while the in-panel collapse control or Escape/backdrop dismisses it. This does not write saved widths or collapse
  preferences, and expanding the workspace restores the inline panel. Do not oscillate
  based on the disclosure's own rendered width. Compare layout CSS pixels for the
  workspace, panel and header controls so zoom cannot keep an inline navigator
  while clipping the location trail.
  Mobile keeps the Vault root link, switcher and content explorer inside the
  disclosure; a persistent, labelled toggle remains outside the hidden panel.
  A Collection deep link may temporarily reveal the tree without overwriting
  the saved preference. The content explorer scrolls independently beneath its
  identity, creation and filter controls. Avoid a repeated title/description
  masthead: Overview alone uses the compact Vault identity header. Operational
  routes begin directly with the control or data surface that performs the task
  (search form, roster toolbar, publication list, settings local nav) and retain
  an `sr-only` H1 for route orientation and heading hierarchy. The shared
  breadcrumb already provides visible location context; do not repeat it.
  Account Settings uses one global modal above the current route, not a page
  or extra workspace rail. Desktop width is capped at 1040px and height at
  760px with 24px viewport clearance. A 56px title row, 208px grouped navigation
  (Account / Connections / privileged Workspace), and independently scrolling
  content keep close/navigation controls available. Use `surface` throughout,
  quiet hairlines, cardless section headings and 20/28px content padding.
  Profile uses a compact avatar identity row and stacked profile/password forms;
  label/input columns and appearance previews respond to their container width.
  Profile photos reuse that identity row, not a new card or modal. Choosing a
  JPEG/PNG/still WebP shows a circular, centered-square preview; Save photo is
  explicit and independent of Save profile. Cancel returns focus to the photo
  picker without discarding text drafts. Removal uses an inline confirmation.
  Pending photo writes participate in Settings' dirty/busy guards; native-file
  picker focus changes alone never close Settings. Recoverable errors preserve
  the saved photo and selected draft. A revision conflict keeps Reload photo
  available even after dismissing the error, and never silently overwrites.
  `UserAvatar` owns the fixed 28/40/48px shapes in the header, account menu and
  Profile, with authenticated, session-scoped images and grapheme initials on
  absence/failure. Photos are self-only; Members/author images remain unchanged.
  Local and SSO users follow the photo capability, independently of SSO-managed
  text fields. Older servers or missing storage retain initials and explain why
  photo editing is unavailable; a request failure is not a feature-detection signal.
  Agent connections preserves three explicit phases, stacked in reading order:
  prepare access, configure, then try a read-only request. Never hide the final
  phase until token creation or offer a placeholder secret as usable config.
  Quickstart and Settings share the same numbered, hairline-separated flow.
  After tool selection, Add AKB presents transport and authentication in separate
  labelled native radio groups. The groups use compact pills, arrow-key selection
  and visible focus in both themes.
  Expiration and write restrictions remain under Advanced options, with the
  reviewed permissions summary always visible before issuance. Keep the form
  mounted across method changes; a hidden draft or uncertain result is not reset.
  Quickstart keeps its header and close controls fixed while only setup content
  scrolls. On narrow screens, step content uses the full available width.
  Focus-trap wrap reveals the focused control inside that scroll region without
  moving the modal or background workspace.
  Below `md`, use a labelled section selector; below `sm`, fill the viewport.
  The workspace route, scroll position and sidebar preference stay unchanged.
  Sidebar, account menu, watched-document management and onboarding open this
  same dialog. Legacy `/settings?tab=` links open the requested section above
  Home; closing returns Home. Settings-owned resource links dismiss the dialog,
  including links to the already-open document. Escape, backdrop, close button
  and section changes guard unsaved edits or newly generated secrets; pending
  writes block those actions. Nested confirmations close before their parent.
  Profile/password dirty and busy guards publish in the same layout commit as
  their edited/saving UI, before another user dismissal. Keep the operation
  owner outside its hidden Activity so proof-time completion releases the guard.
  Restore focus to the invoking control and never persist token secrets.
  Vault Settings follows the Vault Control contract above: one cardless page
  identity and a centered 72rem task frame, with Details, Access, Guide and
  Lifecycle tabs. Only the selected panel is visible; other panels remain
  mounted, hidden and inert to preserve drafts and original revision pins.
  The shared page scale is a 20px H1, 36px neutral icon box and 20px glyph.
  Each panel owns one purpose-led form or action group. At 60rem of actual
  workspace width, Details pairs the description with its permanent address,
  Access compares its three native radio choices side by side, and Lifecycle
  pairs archive and delete actions. Below that width these layouts stack.
  Guide stays centered at a readable prose measure and uses the shared reader
  for both Open guide and Edit guide. Do not add a permanent context sidebar,
  nested page scroll surface, or a second copy of the page title.
  Access names and descriptions retain native radio semantics. Current marks
  the saved policy; Not saved marks an edited choice. Public writing includes
  a warning glyph and its deletion capability. Changing default access applies
  to signed-in AKB users; Publications have independent audience controls.
  Preserve owner-only writes, public-write confirmation, archive/delete
  confirmations, account proof and all existing hash deep links. Each editable
  scope saves independently; tab switches preserve inputs, and navigation away
  still protects unsaved work. Save errors reveal their owning panel without
  overwriting another scope's snapshot or input focus.
  Guide shows a real read-only Markdown preview immediately below its compact
  update-time / actions row. Render headings, paragraphs, lists and code with
  the shared MarkdownRender and authenticated Vault/document adapters, omitting
  frontmatter. Initially show four complete top-level blocks; Show more expands
  in place and Show less collapses. Hide whole later blocks, including their
  focus targets, instead of clipping a live link with an ellipsis or fade.
  Keep one route scroll surface. Center the preview wrapper, including its
  disclosure, at a readable prose measure; retain left-aligned text. Use small document
  headings below the section heading, and unique preview anchor IDs so opening
  the full reader cannot collide with background headings. Guide fragments
  expand and focus their own preview heading; modified clicks open the canonical
  document. Revision-query links retain their query and open the reader. Other
  internal links use the containing Settings departure guard. The toolbar uses
  Open guide / owner-only Edit guide / options and stays mounted across modes.
  At 48rem of section width tools align right; narrower sections stack them
  below the update metadata. Draft/saved status belongs beside the update time.
  Agent view occupies the same full-width content area. Open guide opens the same
  route-backed document reader as Overview and preserves this Settings entry,
  all draft scopes, their revision pins and return focus. Only an exact retained
  guide preview bypasses departure confirmation; full-page promotion or another
  resource still protects unsaved work. Edit guide opens that same route-backed
  document modal directly in body-only edit mode. Reading, editing, saving and
  cancelling stay in this modal; closing returns to Settings and its original
  trigger. History, Agent view
  and Reset to template live in the labelled Guide options menu; resetting still
  requires confirmation. Preserve Guide drafts and their original OCC revision
  across reading modes and failed writes. The danger area has two compact action
  rows with short visible consequences, not a large red-filled banner.
  **Guide routing:** Open guide always starts in the shared document reader.
  The canonical document URL and legacy `/vault/:name/skill` URL stay read-first,
  including fresh tabs; no implicit jump from reading to Settings. Verified owners
  of writable Vaults get an Edit guide button in the shared reader. Its `?view=edit`
  state uses the shared Markdown editor without title or property controls;
  writes include only body and the original OCC revision. The legacy
  `/vault/:name/settings?edit=guide#skill` entry opens the same modal and consumes
  the edit request. Cancel/Save return to reading without reopening edit mode.
  Readers, writers, admins, archived and mirror Vaults retain reading without
  guide-management controls. Historical versions and diffs remain readable.
  Indexing observations open from Overview's single current-Vault status trigger,
  with a short hover/focus explanation and click/tap details. Verified idle status
  is absent; queue, paused, failed and unavailable states remain distinct. No
  separate Indexing details button or global queue badge repeats on Overview.
  They are not editable settings. Unverified/stale/missing
  status must never read as healthy. Keep one desktop sheet scroll surface, no
  forced viewport-height cards or filler information, and match loading geometry.
  All scopes share one workspace-level leave confirmation. Same-path hash history
  retains drafts without a warning; actual departure asks once. Keep editing
  retains every draft, and pending writes block departure. A confirmed departure
  never clears one draft before another guard can cancel navigation. Cancelling a
  picker-origin departure returns focus to the visible Vault picker, with
  Description as a fallback. Account Settings is a separate dialog and is not changed here.
  The expanded Vaults rail and Collections explorer share `RailIdentity`,
  `RailManagement`, `RailCollapseButton`, `RailFilterToggle`, and `RailFilterField`.
  Legacy nonfocused presentations use identity (56px desktop / 40px mobile),
  management (40px), then a full-width 32px search field inside a 40px row.
  The active focused panel instead uses the shared 56px identity and one
  always-visible search/filter/create toolbar described above. The management row says
  Vaults or Collections and owns refresh, filter disclosure, and create; only
  PanelLeftClose / PanelLeftOpen toggles belong in identity headers.
  Name search remains available in empty and filtered-empty states. Additional
  role or resource-type/document-state filters expand on demand below search;
  applied conditions retain a visible count and Reset filters even when folded.
  Changing document state preserves the search text; Archived forces documents
  without silently clearing the query. Collection rows and their overflow
  triggers have a 36px desktop baseline, and both lists use the same rail scrollbar.
  Each collection/resource row owns one continuous hover, focus and selected
  surface. Current resource rows use the quiet selected surface and medium
  title weight without a colored left stripe or negative margin. Keep
  `aria-current="page"` and the independent keyboard focus ring, so location
  and focus remain distinct. Its title control fills the row; the icon-only overflow trigger
  floats at the right edge instead of consuming a separate flex column. Reserve
  text padding so long names never run under it or shift when it appears.
  The trigger stays transparent, including on hover and while its menu is open;
  icon color and a keyboard focus ring provide its individual feedback.
  Fine-pointer desktop rows reveal tools on row hover or focus-within; the
  active row and open menu keep theirs visible. Touch/coarse-pointer and narrow
  layouts keep tools visible with 44px targets and rows. Menu focus and closure
  retain the existing independent action/navigation controls and focus return;
  clicking the overlay must not expand a collection or navigate a resource.
  Root creation belongs in the management row rather
  than at the end of a scrollable tree. Its single create menu and every
  Collection overflow menu share the same document / upload / table /
  Collection vocabulary, with the target Collection preselected in each modal.
  Collection rows keep the human name and one overflow trigger only—never a
  second line of icon counts or sibling action icons that squeeze the name.
  Document rows also remain title-first. For archive recovery, the rail's compact document-state selector
  exposes Current (draft and active), Archived, and All. Archived rows pair a
  quiet archive glyph with an accessible label. The reader owns Archive/Restore
  in its overflow and a compact archived-state restore notice; archive never
  implies deletion or revoked access. Unsupported server filters show a recovery
  notice rather than a false empty inventory. When two documents in the same
  Collection have the same title, and only then, both rows add one quiet
  monospace filename discriminator; generated UUID suffixes collapse to four
  characters. This is ambiguity recovery, not permanent technical metadata.
  When a Collection mixes resource kinds, or one kind exceeds the 20-row
  preview, Documents / Tables / Files become peer disclosure rows with a quiet
  tabular count. Each open group shows its loaded rows; a resource-type filter
  bypasses unrelated kinds. Counts carry `+` until the scoped traversal is complete.
  Small single-kind Collections stay flat. The expandable sidebar retains its
  bounded recursive hierarchy; the main index requests direct children. Name
  search includes descendants of the selected boundary.
  Network work is independently paged: request at most 100 identities at a
  time. The shared `AutoLoadMore` boundary observes the owning scroll pane and
  requests the next page within 240px of its end. The 300-row rendering guard
  also advances on scroll, without a second visible paging button. Vault directory
  cards and sidebar rows progressively reveal 30 entries from the complete
  accessible directory. Overview Collections and content use independent
  cursors so a large Collection catalog cannot hide the content ledger.
  Keep existing rows, focus, and scroll position while appending; never move
  focus merely because a request completed. Delay small append indicators by
  150ms; failures stop automatic retries and show a local retry action. A quiet
  keyboard action remains available to readers that do not trigger scrolling.
  A closed Collection directory stops automatic resource-page requests after
  the Collection catalog has been traversed. Expanding a branch or searching
  resumes demand; the explicit keyboard action stays available. Never stop the
  Collection catalog itself merely because its rows are collapsed.
  While the recursive Vault traversal is incomplete, an expanded Collection
  near the viewport also owns a bounded direct-child cursor (`depth=0`). Keep
  its loading, retry and continuation at the end of that branch, independent of
  unrelated Vault-page errors. Restored offscreen branches wait for scroll
  demand; closing a branch cancels its pending request. On a user disclosure,
  reveal the first child inside the same scroll pane without moving focus or
  hiding sibling Collections. Keep the opening row visible. Further user scroll
  or navigation input cancels a pending reveal so a late response cannot jump
  back to the opening row.
  Server name searches use only their matching cursor, never unfiltered branch
  queries behind the search results.
  Do not show a permanent partial-load or implementation-limit explanation.
  Name/path search is debounced for 250ms, cancels obsolete requests, and queries
  the entire selected Vault/Collection scope on the server. Continue empty
  matching pages while a cursor remains, without a false no-match state. Only
  a completeness receipt permits that claim. These are name searches, not body
  search. Native titles come from verified current revisions, not stale indexes.
  Unknown recursive Collection contents require the typed recursive
  deletion confirmation, never an empty-Collection assumption. Details labels
  loaded counts unless the complete, unfiltered archive-inclusive scope is
  available. Older servers without paging receipts show an update notice.
  Each group can be manually collapsed even while its resource is open in the
  reader. New resource navigation reveals its actual Collection and kind once;
  tree refresh does not undo a manual collapse. File/table ownership comes from
  the browse hierarchy, not an assumption that their IDs encode a path.
  The explorer's Filter resources searches names/paths inside the sidebar,
  never resource bodies or a separate modal. A compact, name-filterable
  Collection selector inside the Filters disclosure defaults to All collections; a selected path
  limits search to that Collection and descendants, excluding sibling prefixes.
  Browsing without a name query shows that Collection’s direct children.
  Its clear action preserves the text/type/state filters. Collection overflow's
  reader-accessible Search in collection selects that same inline boundary and
  opens Filters and focuses Filter resources without navigation. A collapsed
  scope remains active and contributes to the filter count; Reset filters also
  clears it while preserving the name query. Keep the selected boundary and
  Includes sub-collections explanation inside the disclosure even with no matches. Vault or
  account changes reset this temporary search context. Resource kind and archive
  filters still compose with the scope, and refreshed data never broadens it.
  The details
  action is the stable place to review the complete typed counts and Collection
  summary and, when supported by the connected backend, edit it.
  Older backends keep the current summary readable
  and surface an explicit compatibility notice instead of failing silently.
  A read-only permission notice is a flush, full-width policy bar directly above
  the settings tabs, with a bottom hairline and no card margin or rounded shell.
  In the active panel, each governance section uses a cardless section
  anchor above its settings panel: a sentence-case H2, one meaningfully toned
  icon, a concise description, and a full-width neutral hairline. The bordered
  panel below contains only controls and feedback, so headings remain easy to
  scan instead of reading as the first row inside each card. Generous
  inter-section rhythm separates scopes without implying a numbered workflow.
  Danger zone keeps its semantic in-panel warning header because that boundary
  communicates risk rather than ordinary section hierarchy.
- **Document composition workspace**: Match the reader's white surface,
  compact toolbar and structural hairlines. Keep the modal's
  existing responsive geometry, backdrop/unsaved-draft protection, and native
  file-picker safeguards. A single 56px header holds Vault context, New document,
  Create, and Close; technical URI previews and a second masthead are unnecessary.
  At 52rem of actual dialog width, place a dedicated 18rem Document details rail
  to the right of the writing canvas; use 20rem from 72rem. Collection is the
  first, visibly required field, followed by Summary, document type, domain and
  tags. These fields stay visible rather than hiding behind a Details disclosure.
  A neutral vertical hairline, not a nested card, separates the two independently
  scrolling regions. On narrow dialogs, details follow writing in one scroll
  flow; a compact fixed Collection row below the header shows the chosen path
  (or a required prompt) and focuses the actual Collection field when activated.
  Title and body share ordinary 16px/24px responsive text insets, without a
  centered title measure, outer card padding or a metadata band above the title.
  The editor toolbar remains attached to its writing surface. A compact footer reports local draft/upload state and character
  count without competing with Create. Preserve existing upload, duplicate-title,
  collection validation, and submission contracts.
- **Vault Overview workspace**: Use a content-first library inside the shared
  16/24/32px route gutters and centered 80rem frame. Keep a cardless Vault icon,
  20px wrapping H1, 20px glyph in a 36px neutral icon box, a full-row description, and one
  compact metadata row. Do not repeat the address-copy icon or Owner role badge.
  State actual ownership once with a visible Owner label; distinguish other
  users' access with `Your access: writer/admin/reader`. Unknown visibility and
  indexing remain unavailable, never healthy or Private. Preserve the named
  access popover, signed-in access explanation and keyboard return focus.
  Keep only the compact orange `+ New` menu beside the Vault title, including
  narrow layouts. Put the Vault guide immediately beside the actual Owner in
  one wrapping metadata group. Its read/check/retry state remains contextual to
  ownership, separate from page actions. Place Graph, Publications, Members and
  Settings at the right of the content-kind tabs, grouped into knowledge views
  (Graph, Publications) and administration (Members, Settings) with one quiet
  vertical separator. Use compact ghost icon/text links; retain the underline
  treatment only for actual content tabs. Both share one unframed band below
  the masthead. Let the entire page-navigation group wrap below the tabs when
  available width is insufficient; retain readable labels and 44px touch targets.
  Each remains a native guarded link. Never force both groups into a narrow
  line or add an enclosing box around the band. Never float plain
  navigation links beside ownership or hide destinations behind Manage. Preserve
  native modifier clicks and departure guards. Show a known member count only
  beside Members, without repeating that destination in metadata; unavailable
  member counts stay absent. Accepted
  page navigation focuses the destination, while blocked navigation retains its
  source. Guide retains its native URL, route-backed preview and return focus;
  classification remains its accessible description. Guide loading/retry and
  writable-local-Vault setup actions remain available without a repeated card.
  Creation stays available only after current permissions and any requested
  Collection are verified. Preserve selected-Collection defaults and dialog
  drafts, access-proof masking, account boundaries and post-create refreshes.

  A full-width Contents region contains Collections / Documents / Tables / Files
  tabs with authoritative Vault totals and labelled dashes for missing values.
  These are inventory totals, never counts of only a downloaded page. Resource
  tabs request their own kind recursively using bounded server pages. Name search
  crosses the whole Vault and all resource kinds, independent of the tab and
  Collection; show Search results while it is active. Clearing search restores
  the selected Collection. Tabs support keyboard focus then Enter/Space and
  assistive clicks, with one history entry per activation. Do not offer a
  last-updated sort without a matching bounded server ordering contract.

  Keep one continuous route scroll surface. The full-width search field and
  compact grid/list control are separate controls on one row; view controls
  only appear when Collection results are present. Persist the appearance
  preference without affecting resource permissions. Collections use compact
  index sheets with a stacked-library glyph, full wrapping names, real summaries
  and verified document counts when supplied; never derive recursive counts from
  a partial tree. Native Collection links show direct subcollections and resource
  siblings, with a predictable immediate-parent/root return and encoded paths.
  Preserve browser history, modified clicks, verified ancestry, access-scoped
  caches, revoked-cache masking and automatic next-page demand. Resources use
  title-first rows. The selected root kind already has a visible tab label;
  keep its repeated directory heading accessible but visually hidden. Collection
  breadcrumbs and Search results headings remain visible. Loading matches the chosen cards or rows; failures retain
  authorized previous data and expose bounded retry.

  Primary content precedes the uniquely labelled complementary aside in DOM
  order at every width. At 65rem of actual content width, spend a 15.5rem column
  plus 28px gap on Recently updated / Version history. Below that size they
  follow the directory; the document-update ledger uses two columns from 42rem.
  These are container queries so navigator resizing cannot crush the directory.
  The ledger is unframed with quiet hairlines, document titles and Collection
  paths, without duplicated filenames or commit hashes. The current API reports
  document writes only; table/file inventory must not masquerade as recent
  activity. Show four updates, with an explicit disclosure for more. Version
  history starts as one compact disclosure row; show its commit entries and
  existing full-log route after expansion. History entries wrap within the
  available rail, without a desktop four-column minimum width.
  Independent context errors retain their own loading/retry state even when
  Vault details fail. Verified-empty Vaults retain the same identity and tabs,
  omit the aside, and show creation plus connected import/guide/agent setup
  actions above the directory. Do not invent metrics or use tall filler panels.
  At narrow widths, metadata wraps and tab counts stack inside four equal
  columns; do not wrap only the final resource tab onto a separate row. Retain
  visible keyboard focus, 44px touch targets, theme contrast and reduced motion.
- **Graph workspace**: Graph is a search-first relationship explorer, not a
  settings page or dashboard. It runs full-bleed inside `VaultShell` with no
  repeated page masthead. A bounded floating tool dock sits 12px inside the
  canvas, capped at 56rem; no full-width toolbar or legend band consumes a row
  above the scene. Use an opaque surface, hairline and soft shadow so controls
  stay readable over nodes. Graph/List view controls lead with a teal underline,
  followed by a bounded resource finder and Filters / icon-only More actions.
  On narrow workspaces the view controls sit
  above the finder/actions; DOM and keyboard order follow that same sequence.
  Secondary layout, saved-view and help tools live in More.
  A separate content-sized floating legend pairs each resource kind's canvas marker with its
  label, loaded count and visibility check, without three competing selected
  fills. Hidden kinds use a struck-through label and lose the check; they are
  still operable. These are independent pressed-state filter buttons,
  not tabs; hidden kinds retain their counts and remain recoverable. Counts
  describe the loaded map, not an assumed complete Vault inventory. A
  focused-neighborhood breadcrumb and a labelled "Hop" dropdown (1 to 5) appear
  around a focus; a labelled "Period" dropdown (All time, 1 day, 7 days, 30
  days) sits beside it and in the whole-Vault strip, keeping only resources
  whose `updated_at` falls in the window (the focus, the selection, revealed
  resources and resources without a reported time always stay), applied
  before the walk so it never passes through a hidden resource. Around a focus the canvas colours each resource by its hop distance —
  focus `cat-5`, then `cat-1`, `cat-2`, `cat-3`, `hop-4`, `hop-5` for 1 to 5 hops, a
  lightness-ramped run of the categorical scale — and shape alone carries the
  kind; a compact hop legend beside the control names each colour, and the
  kind legend's markers turn neutral so they do not claim a colour the map is
  not using. Around a focus, "Strong links only" is on by default: the map
  follows explicit relations outward from the focus (and back along
  `derived_from` and `depends_on`: what was derived from a resource and what
  depends on it, i.e. the services an incident's service affects), so shared context such as a cluster ends the
  walk instead of pulling in every other resource that shares it. A "Direction" toggle (Outgoing, the default;
  Incoming; All) switches the walk: Incoming loads the incoming connections (every strong link that points at a
  reached resource, such as the incidents that name a service) and follows them back to the chosen hop, All does
  both; the extra load runs beside the drawn map; the focus's
  own body links, and those of every strongly reached resource short of the
  chosen depth (one step further out), are weak neighbours that are never
  followed. "Strong links only" is the one strength control: on, no weak line
  and no resource joined by weak links alone is drawn, including resources
  brought in by "Load connections"; off, the weak neighbours show, faded. Around a focus the map
  is concentric: the focus at the centre and each strongly reached resource on
  its hop's ring (weak neighbours just outside the deepest ring); only the
  walk's backbone (the edge that first reached each resource) pulls in the
  layout and draws at full weight, other strong edges among the kept resources
  stay faint until a resource is selected. A note says where the strong walk
  ends. Labels are titles (the file name without path or extension when the
  server has no title) cut to 15 characters on one line (the inspector and
  tooltip carry the full title), prefixed by a muted category (document type,
  else collection) when the map holds more than one;
  around a focus they sit on the far side of their dot from the focus and are
  prioritised by distance. A Vault without explicit relations around the focus shows all
  connections with a one-line notice. The whole-Vault map carries a visible note when it leaves anything out (resources
  past its best-connected set, hidden body links), pointing to Focus for the full connections. It also defaults to
  strong links only (body links drawn only when it is turned off) and colours
  resources by collection: the four largest collections take `cat-1`..`cat-4`,
  the rest share `cat-6`, named in a compact legend; shape still carries the
  kind. A fit keeps the map below the floating tools. Keep gesture instructions in Help, not another persistent title row.
  Measure the dock's actual height after wrapping: List's scroll viewport,
  inspector, relationship details, and notices must begin below it. Focusable
  canvas labels must also stay clear. Empty space around floating controls
  passes pointer gestures through to the canvas; only the controls catch input.
  Honest loaded-resource/relationship counts live at the canvas foot.
  Relation kinds, hidden resources, and orphan decluttering live
  behind Filters rather than in a permanent left rail; resource types are also
  available there. The graph canvas owns the remaining
  workspace: a Three.js/WebGL scene shown as a flat map by default (every
  resource on one plane, seen from straight above, no rotation) with a 2D / 3D
  choice in the bottom tools that the browser remembers; 3D is the
  perspective volume with compact orbit buttons. Zoom/fit/pan tools serve both. Use Obsidian-inspired unlit, camera-facing dots and
  plain projected text, never glossy spheres, cubes, boxed labels or lighting.
  Dot radius stays bounded in screen pixels, including single-resource fit and
  zoom; loaded connections modestly increase size. Small flat circles identify
  documents (`cat-1`), squares tables (`cat-3`), and diamonds files (`cat-4`).
  The visible legend uses the same silhouettes and tokens; List, filters, label
  tooltips and the inspector retain explicit kind text. A separate teal ring
  marks selection without erasing the resource's kind color or shape. Neutral
  curved lines preserve parallel relationships;
  dashed lines mean weak connections (body links, or a relation made weak via `edge_type`), not a different relation type; strength comes from the server's `edge_type` (explicit relations strong by default) and is never inferred from the relation label. Where a strong connection joins two resources, a weak one between the same two is not drawn and the inspector lists the pair once. Selection accents
  only the resource and its immediate connections. All initial scenes use
  off-thread force layout in the chosen dimension (two for the flat map, three
  for 3D), never row/column packing or a tilted plane; switching dimension
  lays the map out afresh. Projected labels face the reader and avoid overlap; zoom,
  selection or List reveals dense titles. Selection, theme and filtering do
  not restart layout; incremental expansion fixes existing coordinates.
  On the flat map, dragging the background pans and arrow keys pan; in 3D,
  left-drag orbits and right-drag pans. Scroll/pinch zooms in both. Dragging a
  resource moves that resource (on its camera-facing plane, z = 0 on the flat
  map) with its lines attached and never selects it; it keeps that place
  through later layouts until Rearrange. There is no automatic camera motion;
  buttons and canvas keyboard shortcuts provide alternatives. Pinning is
  explicit. WebGL2 initialization/context failure offers List instead
  of silently substituting another renderer. Selecting a node opens a 22rem overlay inspector and never
  narrows the canvas. The inspector prioritizes the title (a link that opens the resource in the vault)
  and location, Focus (the primary action: make it the centre of the map),
  Preview and Load connections; Outgoing and Incoming connections start folded; summary and secondary
  copy/pin/hide tools remain subordinate. Whole-Vault search changes to a focused neighborhood while click
  selection remains highlight-only. A first-class List view is the keyboard and
  assistive-technology source of truth, progressively revealing at most 50 rows
  at a time. Drag, double-click, and right-click remain accelerators only; every
  essential action has a visible single-pointer/keyboard route. Mobile defaults
  to List and presents a bounded bottom inspector without a blocking backdrop.
  Map movement also has buttons on narrow workspaces. Empty Vault,
  filtered-empty, load failure, and resources-without-relationships are distinct
  stable states. When resources exist but no edges do, preserve the canvas and
  keep every isolated resource selectable; a compact non-blocking notice explains
  why no lines are present, while List remains an explicit alternate view. A
  desktop visit always opens the primary Graph view rather than restoring a stale
  List preference; mobile still defaults to List. The full graph continues to use
  the existing overview/neighborhood/search/relations endpoints, hides absent
  optional metadata from older backends, and never surfaces Graph health.
- **Members workspace**: Follow the Public links single-ledger structure and its
  shell-owned responsive gutters. A cardless `WorkspaceSectionHeader` anchors
  Members, member count, and Invite; omit redundant introductory copy.
  Start with the member list (or its filter), not Vault-wide settings. Public
  access controls belong in Settings, without a second shortcut above the roster.
  Only a known public-access policy adds a brief note below the list explaining
  that signed-in people outside the roster can also read or write. Omit that note
  for private/unknown policy; archived/mirrored vaults must not promise writes.
  Roles and capabilities are secondary guidance behind a labelled help icon in
  the Role column, not a permanent inspector competing with the roster. Preserve the
  hierarchy (Owner → Admin → Writer → Reader), mark the viewer’s role, and restore
  focus to the launcher on dismissal.
  The ledger combines name and contact into one identity cell, followed by role
  and a separate overflow-action column. Joined is shown only when the actual
  content container has room, rather than using viewport breakpoints that ignore
  both left navigation rails. Long names and emails wrap; compact screens omit
  decorative avatars. Role selectors keep a 32px desktop / 44px touch target with neutral
  surfaces and foreground text in both themes, not competing role-colored fills.
  The page header uses the shared 20px title and 36px icon box with a 20px glyph; names use 13px medium,
  contact metadata stays 12px, and ledger cells use 12px vertical padding.
  Filtering appears for more than eight members and remains visible while active.
  Keep invite, role changes with Undo, revoke and ownership-transfer confirmations.
  Reader and unknown-role views do not expose management controls; row actions
  wait for the current user identity and exclude the owner and self.
  The ledger ends after its content, without a forced full-height frame or nested
  roster scrollbar. The shared route viewport scrolls long member lists.
- **Resource reading shell**: Document, File and Table routes use one resolved
  location trail (`Vault / Collection ancestry / human title (kind)`) and one
  `ResourceCommandRow`. Document metadata and reading tools share this row;
  all three readers use a flat full-width canvas. Desktop puts the
  trail in the existing 56px app header without a page menu or middle section
  navigation; a separate command row owns resource
  actions and optional metadata. Do not add another Explore menu or menu on the title.
  Collections remains dedicated to browsing resources. The Vault crumb is a direct Overview
  link. Location never inherits metadata's small-screen hiding rules; mobile
  uses the same trail beside the parent-return icon below its app header.
  Previews keep a local identity header with Open
  in vault and Close together; no Vault section menu inside the preview or in
  its inactive background header. Promotion opens this same document/mode.
  `ResourceLocationProvider` scopes labels to the current identity, route and
  access revision. Resolved resource data supplies the title and canonical
  collection; a bounded authorized ancestry lookup resolves ancestor display
  names. Never infer a human title from a UUID or expose a previous resource's
  name during loading/denied/account-change states.
  Deep ancestry collapses behind a keyboard-operable menu, which retains all
  Collection destinations even when the parent crumb is hidden on small screens.
  Keep one leading 16px Box glyph beside the Vault name; Collection crumbs and
  their ancestry menu use text only. Quiet slash separators and regular-weight
  ancestor links lead to the stronger current title. FileText / File / Table2
  appears directly after that title as a muted, non-shrinking 16px kind marker,
  not an independently aligned header action or a button. Keep the glyphs
  decorative and the resource kind available to assistive technology without
  repeating it as a visible text suffix. Truncated Collection links reveal their
  complete name on hover/focus.
  Below 20rem of actual resource-trail width, the leading Vault link keeps its
  Box in a 36px-wide target with its full name available to assistive technology
  and in its title. Hide only its visual text so the current resource title
  receives space before ancestors. The direct Overview destination and ancestry
  disclosure remain reachable; the global Vault menu keeps its explicit label.
  The current title is passive text, never a second navigation menu or an
  expansion control. Truncated titles reveal their full value on hover/focus;
  Document info also wraps the full title for touch access.
  Preserve the parent and resource title before secondary ancestry.
- **Document workspace**: the location trail is the sole visible document
  identity. Keep one semantic `h1#doc-title` and preserve authored headings.
  Prose link color, underline and hover feedback require an actual `href` or
  a keyboard-operable editor reference with a resolved runtime destination.
  Unresolved, excluded and unavailable automatic references inherit surrounding
  text color, weight and cursor in both themes; product names such as
  `ConnectX-7` must not imply navigation. Explicit Markdown links keep their
  existing destination and availability feedback.
  Full-page readers use the shared Reading Studio composition described above:
  a continuous header with Preview / Raw, reference count, Copy, icon-only Edit and More.
  Author, Last edited and lifecycle state sit below the authored title. Search
  previews retain their compact byline in the command row with direct copy and
  details controls. All icon-only actions keep named tooltips. Read modes use a white/slate surface,
  neutral outer stroke and sliding teal selection outline, without a gray inset
  or shadow. Keep radiogroup semantics, arrow/Home/End selection and one tab stop.
  Mode tooltips require a deliberate 600ms pointer hover. Focus and keyboard
  selection never open a popup; selecting either mode dismisses its tooltip.
  Accessible radio names and checked state always identify the active mode.
  Fine-pointer controls use 28px targets and 14px glyphs from 41rem of command
  space, matching the minimum inline Vault canvas; narrower or coarse-pointer
  controls retain 44px targets and 16px glyphs. The command row has a 40px
  baseline (48px on coarse pointers), including its bottom hairline. Use 3px
  vertical padding on fine pointers and 1px on coarse pointers. Use a 20px
  horizontal chrome inset, matching the app title row. Author and Last edited keep a quiet 12px scale with 12px between facts.
  Below
  40rem, the byline/status form a quiet second line so the full toolbar fits 320px.
  Author uses the API's resolved creator name, with a human-readable legacy
  creator as fallback. Never display a raw UUID or invent a creator from the
  current viewer, Vault owner or revision editor. Long names wrap within the
  available width, without moving actions outside the viewport. Show only
  known information; do not reserve an empty Author label. Route-backed
  previews and full-page readers share this presentation. Creation time,
  Collection/path, type, status, tags and revision details remain in Properties
  and Version history instead of adding a second metadata band.
  Summary is ordinary muted 13px / 1.6 text directly after the first authored heading,
  or before a headingless body, with the same centered reading measure. Do not
  add a Summary label, card, icon disclosure or duplicate title. Use the shared
  viewer's presentation-only `afterLeadingHeading` slot: never split/rewrite
  Markdown, alter heading anchors, or include metadata in copied source.
  Only overflowing text moves slowly, with pauses at both ends and clearance
  beyond the right fade so the final characters become completely readable.
  Hover/focus pauses motion; an explicit Pause/Resume control remains available.
  Focus allows native horizontal scrolling from the beginning. Reduced motion
  wraps the full text and removes motion controls. Offscreen/hidden-document
  summaries pause, and resource/summary changes reset local animation state.
  Missing or invalid dates remain absent in the toolbar and say Not available
  in Properties. Last edited uses `updated_at` with exact localized time and
  timezone on hover/focus. Historical/diff views instead use Version saved
  from the matching history entry, never the current metadata timestamp.
  Copy document link, Copy markdown, Publish / Public link, Watch, Pin and
  management commands live in overflow before location/lifecycle actions. Publication
  still opens options before any public write and preserves permission reasons.
  Keep publication and clipboard fallback controllers mounted when menus close.
  Failed clipboard access offers manual copying and returns to the invoking
  control. Keep one persistent toolbar copy control across Preview / Raw so
  failed clipboard access retains its manual-copy dialog and return focus.
  At reader command widths of 20rem or less, the copy shortcut yields to its
  existing overflow action. Keep the menu visible with full touch targets;
  allow command wrapping when text scaling needs more room.
  Reading width has no user-facing control. Preview, Raw and loading use one
  automatic centered 52rem measure with container-responsive 16–32px side insets
  and 16px block padding. The first authored block has no extra top margin.
  Reading headings use the same Pretendard family as the app, weight 550,
  with a 22 / 18 / 16px scale (20px primary headings on mobile) and 24px / 8px
  block margins. Mode controls keep an inset focus ring so keyboard focus does
  not inflate the compact outline control. The summary row
  is 28px on wide readers, with 20px separation before the authored body.
  Body text uses 16px / 1.65. Prose, headings, tables, images and code share the
  same measure; wide code/tables scroll in their own keyboard-accessible regions.
  Target the actual `.ProseMirror` / `.tableWrapper` DOM. Images retain aspect
  and natural size and shrink within the reading measure without stretching.
  Toolbar and canvas share `surface` without outer cards or duplicate title bands.
  Reading navigation, information and management have separate locations.
  Contents is always visible in a 13.5rem right rail when the actual primary
  reading frame is at least 50rem wide and 20rem tall, independent of viewport
  width or an open reference pane. Smaller frames use a single right-aligned
  Contents strip above the article and a modal right sheet. Mount only one
  outline, preserve canvas scroll, reveal folded ancestors when following a
  heading, and return focus to the trigger on dismissal or the heading on selection.
  Preview/Raw and Find are direct toolbar controls; Reading settings opens from
  More and returns focus to that menu trigger. Raw explains
  how to return to Preview for heading navigation; edit and diff hide Contents.
  Details is a quiet labelled action beside Author / Last edited / Draft. Its
  stable dialog contains mutually exclusive Properties and Version history tabs
  with manual keyboard activation. It never changes into a docked pane on resize.
  Properties presents identity/location, provenance/times, classification, then
  size/revision. History wraps messages and author names beside a fixed comparison
  target. Close/Escape returns to the invoking control. Supporting editors preserve
  drafts and restore their own opener. Connections are managed from Connection
  details in the reference rail, on their own surface; no outline or history is
  mixed into it. More contains commands, not duplicate reading/information entry
  points. Reading settings is a preference command in More. Full timestamps,
  size, author and tags live in Properties; omit duplicate
  Summary and technical URI rows. Section-fold controls live in noneditable
  heading widgets with a reserved 24px fine / 44px coarse target; never position
  them over prose using measured viewport coordinates. Heading presentation uses
  editor-owned node views so live controls survive level/anchor changes without
  changing Markdown source. Ordinary prose and bullet-gap clicks never fold sections.
  Publication management uses its own verified writer-or-higher policy, rejects
  read-only Vaults and historical/diff views, and preserves exact server errors.
  Existing links use a Public link label, not a claim of live availability:
  expiry, passwords and view limits may apply. Its disclosure offers a selectable
  URL, honest copy feedback/manual recovery, Open link, the publication registry,
  and an explicit confirmation before removing all document public links.
  Publishing and existing-link disclosure share a nonmodal, 340px popover anchored 8px below the
  overflow button's right edge. Constrain and reposition it at viewport boundaries;
  use internal scrolling on short screens. No backdrop, body scroll lock or
  article reflow. Outside actions remain usable on the first click; Escape,
  Close and the same trigger dismiss it. Within a document preview, portal it
  inside that dialog's focus boundary. Initial publishing reviews password,
  expiry and view limits before the explicit Publish submission. On short
  screens its heading scrolls with the options and its action footer stays
  visible. Pending submission prevents dismissal/repeated writes; errors keep
  entered options and scroll only the publication surface into view. Success
  changes this same popover to the ready URL and copy actions. Destructive
  unpublishing keeps its confirmation dialog; cancelling returns to the
  popover's Unpublish action. Publication retains its explicit text label in
  overflow on full pages and previews. Edit hides publishing until the draft
  is saved or cancelled.
  Edit uses the context command row for visible draft/upload state and Cancel /
  Save changes. It never adds another `Editing document` band. Clean Cancel exits;
  unsaved Cancel retains its confirmation. Same-account access verification must
  preserve the live editor draft even if a permission-scoped query remounts it;
  switching accounts resets local editor state.
  Full-viewer Vault links ask before leaving unsaved edits and keep the existing
  local-draft recovery behavior. Keep editing is always available; navigation
  cannot abandon an active save or image upload. Modified/new-tab link gestures
  remain ordinary browser navigation and do not dismiss the current editor.
  Create and Edit use `DocumentAuthoringLayout` and `DocumentDetailsFields`.
  At 52rem of available container width, details occupy an independently
  scrolling 18rem right rail (20rem at 72rem); narrower workspaces stack them
  below the body with a Document details focus shortcut. Read mode uses the
  separate Contents rail and Details dialog described above. Existing Collection is read-only; Move remains separate.
  Edit owns title, body and details as one revision-checked document form. One
  Save changes patches only edited fields; local drafts include both original
  and edited metadata, and older text-only drafts remain recoverable. Its title field sits
  immediately above the editor and one Save changes action patches whichever
  values changed. Use a borderless document-scale title with a visible small
  label. Keep the title fluid with 16px / 24px responsive side insets, independent
  of the centered body measure. Omit technical title help; show validation and
  duplicate-title feedback only when needed. Local draft feedback below the editor
  uses the same side insets, 12px vertical padding and a quiet top divider, never
  flush against the canvas edge. Entering Edit starts at
  the title without scrolling the surrounding workspace. Formatting and the
  compact `Visual` / `Markdown` mode menu share one control row; do not add a
  separate WYSIWYG / Source band. Markdown remains available as a secondary
  editing mode, and returning to Visual must retain the same draft and assets.
  The system-created slug/path remains stable, so editing the
  display title does not move links or history. File names are not a user-editable
  field, and the header overflow contains location/lifecycle actions such as
  `Move document` and Delete—not a competing `Rename title` flow. When Move is
  unavailable, it remains visible with the exact permission, historical-version,
  mirror, or reserved-guide reason. The move dialog is a destination review
  rather than a generic metadata form: it keeps the human title primary and
  compares current and target Collections. Exact current and expected paths sit
  behind a technical review disclosure, and an optional Git commit message
  remains available. Create, title edits, and move share one **soft uniqueness**
  rule: an exact NFC-normalized title (outer whitespace ignored, case and inner
  whitespace preserved) in the same Collection is a conflict in interactive UI.
  The notice prioritizes `Open existing`, then changing the title or Collection;
  an explicit low-emphasis action can still keep both. If title and body are
  both identical, use stronger duplicate-copy language. Visibly different titles
  that normalize to the same slug proceed automatically—the backend assigns a
  collision-safe path and the UI does not expose a filename editor. Interactive
  writes request server-side rejection first and retry with allow only after the
  user chooses the exception; legacy API, MCP, agent, and import callers retain
  lossless allow-by-default behavior. Submission
  preserves entered values on failure; after success the backend-returned path
  is authoritative, the reader replaces the stale route, and a compact status
  notice names the destination Collection. Git history, old-URI aliases,
  relations, and publication rewrites remain backend responsibilities.
  Composer images use a 10 MB transfer ceiling and the asset service's 12 MP /
  8,192px decode boundary. The client automatically fits oversized still PNG,
  JPEG, and WebP images to that resolution before upload so a highly compressed
  camera photo is not rejected based on decoded size alone; animated GIFs are
  never flattened silently. Upload errors stay inside the editor with an
  announced reason and explicit recovery: Retry appears only for transient
  failures, while Choose another and Dismiss are always available.
  Tables and images are atomic authoring blocks, so the editor always maintains
  a trailing paragraph as a keyboard and pointer escape route. An editable table
  owns one compact caption toolbar with labelled Row, Column, and Continue below
  actions plus a spatially separated Delete table control; GFM tables remain
  rectangular because merged cells cannot round-trip to Markdown. Removing a
  table restores focus to the following text block and remains reversible through
  editor Undo. Image removal is an always-discoverable neutral `X` inset at the
  image's own top-right corner—not the document measure's edge—and returns focus
  to the nearest text block. All block controls are omitted in read-only mode,
  use Lucide icons, expose accessible names, and never rely on hover alone.
  A document opened from Search uses this same reader inside a route-backed
  preview dialog rather than replacing the result ledger. Every launching
  surface uses the same viewport-centered geometry: from 640px, all four outer
  insets use `clamp(1rem, 2vw, 3rem)` (16–48px); narrower screens use a full-screen
  reader. Never measure background sidebars to position or size this dialog.
  Resizing reflows it with CSS, without a stale opening-time DOM measurement.
  The launching query, filters, scroll position, browser Back behavior and
  result focus remain preserved. Clicking the backdrop closes a reading preview;
  editing ignores backdrop/focus-outside events (including native file pickers).
  Inside the dialog, Preview and Raw use the same automatic reading measure and
  container-responsive insets as the full page. The compact file
  identity line exposes the current Vault as a labelled link, deliberately
  leaving the preview for that Vault Overview when selected. Its URL is still the canonical
  document route; clearing the preview history state promotes it to the normal
  full-page reader. Preview / Raw, Edit, save and Cancel retain preview state.
  Only Open in vault explicitly promotes the reader. Save/Cancel return to
  the previous reading mode, scroll position and Edit control. X, Escape,
  breadcrumbs and indexed browser Back/Forward protect unsaved work; navigation
  waits for active uploads/saves. Escape first dismisses an open editor menu.
- **File workspace**: use the shared location trail, single command row and flat
  full-bleed viewer. The breadcrumb title is the resolved human filename, not a
  repeated URI. Format and byte size are quiet command metadata; Download, Info
  and existing permission-aware lifecycle actions remain explicit. Info discloses
  description, uploader and creation date without an extra context band. Images,
  PDF, HTML, JSON and text retain the existing preview renderer and download /
  retry states. Resource discovery and body loading have separate compact
  `LoadingState` boundaries; neither recreates a large identity card. Account or
  access-revision changes clear previously resolved file labels and metadata.
- **Table workspace**: table routes use the same resource shell, but the data
  grid—not schema prose—is the primary canvas. The shared breadcrumb owns table
  identity; one command row holds permission state, row/column totals and Schema.
  Reader access remains explicitly read-only. Writer and higher roles receive
  one orange `Add row` action plus an always-keyboard-reachable trailing action
  cell for Edit/Delete; archived and external-git Vaults stay read-only even
  when the member role would otherwise permit writes. Row mutations use the
  structured REST endpoints—not a browser-composed SQL statement—and key every
  Edit/Delete by the system UUID so an unfiltered mutation is impossible.
  Add/Edit opens a schema-derived dialog with visible labels, type hints,
  inline validation, nullable state, and server-managed identity/audit fields
  omitted. Delete uses `ConfirmDialog`, keeps failures inline, and successful
  mutations refresh both the grid and explorer counts with polite status text.
  The records frame begins with one connected server-query bar: Filters opens a
  schema-aware condition dialog, active conditions remain visible as removable
  wrapping chips, and column-header buttons expose single-column sort with
  `aria-sort`. Page, 25/50/100 row size, sort, and repeated filters round-trip
  through the route query string so refresh, Back, and shared links restore the
  same view. Multi-value filters use comma-delimited input; when a declared enum
  choice itself contains a comma, the UI keeps exact `is` matching available and
  omits the ambiguous multi-value condition. The footer reports the visible
  range and says Total not counted until an explicit Count rows request.
  Ordinary navigation fetches one extra row to determine whether Next exists,
  without counting every matching record or every table in the catalog.
  First/previous/direct-page/next remain available; a successful exact count
  adds Last and counted page totals. Counts describe that requested snapshot,
  never a planner estimate; filters, access/account changes, refresh and row
  mutations clear them. Count failure leaves browsing and retry available.
  A filtered count must never be shown as the table-deletion row count.
  Server pagination—not a
  client-side slice or an all-row fetch—is the large-table boundary; prior rows
  stay visible and `aria-busy` during a transition. Every order adds the system
  UUID as a deterministic tie-breaker.
  Interactive edits and deletes add the row's loaded `updated_at` to their UUID
  predicate. A zero-row mutation is a concurrency conflict, never a silent
  success: Edit preserves the draft and offers Reload current values or an
  explicit Overwrite anyway. Overwrite revalidates and serializes the current
  visible draft rather than replaying the payload that first encountered the
  conflict. Delete refreshes the row and requires a second
  reviewed confirmation. Rows without legacy audit metadata retain exact-ID
  mutation behavior without claiming conflict protection.
  DDL remains a separately governed concern rather than sharing the frequent
  row-action surface: direct Alter/Drop is admin-only, while the idempotent
  migration contract retains its existing writer policy.
  Command metadata carries the table description when space permits. A
  single flat data surface fills the remaining height and owns both horizontal
  and vertical scrolling; its header and row-index column remain sticky, while
  cell values use sans/tabular typography unless the value itself is structured
  data. Cell values never hide content behind hover alone, and reading one never
  covers the grid: the cells share one roving tab stop, arrow keys and Home/End
  (with Ctrl, the first or last row) move it, and Enter or Space expands the
  focused cell in place; a press expands a cell whose value is partly hidden.
  A cell's accessible name is its value, so moving between cells reads the
  values; its row, column and the Enter hint are its description.
  The cell then shows the full value (indented JSON, or text with its line
  breaks), selectable, with Copy value and Collapse, and scrolls inside itself
  past about half the viewport; the row grows and the column keeps its width.
  Several cells may stay expanded; Collapse or Escape returns focus to the
  cell. A press on a fully visible value leaves it selectable text. The
  records bar's Wrap text toggle, remembered per browser,
  switches cells from one truncated line to at most six wrapped, top-aligned
  lines; wrapping alone never widens a column. Every data column's right border
  is a resize handle along its whole height, header and body alike: hovering
  shows a teal guide line, dragging moves the guide and applies the width on
  release (80–960px), and a double-click restores the automatic width. Widths
  are remembered per table and browser, and each header border is a focusable
  separator that arrow keys resize (Enter restores). The row-number and
  row-action columns keep fixed widths.
  Responsive layouts preserve the grid via a focusable horizontal-scroll
  region rather than converting records into unrelated cards. Schema opens as a
  right overlay inspector and never reduces data width; it returns focus on
  Close, backdrop click, or Escape. The inspector reads as a compact data
  dictionary: a three-value overview exposes column, primary-key, and required
  counts before a semantic `# | Column | Data type | Constraints` table. Every
  row keeps stored order, identifier, type, and explicit Required/Nullable text
  on stable visual axes; primary-key rows add both a key icon/label and a
  restrained teal surface so color is never the only signal. On narrow screens
  this table scrolls inside the inspector rather than compressing or stacking
  unlike values. Loading, empty, query-error, and sampled-result states all
  retain the same outer frame.

---

## 10. Radius, elevation, z-index

- **Radius**: `--radius-sm .5rem` (chips, focus insets) · `-md .75` (buttons,
  inputs) · `-lg .875` (cards, panels, lists) · `-xl 1rem` (dialogs, hero) ·
  `-full 9999px` (pills, avatars, dots). Always reference the `--radius-*`
  tokens through Tailwind arbitrary radius utilities.
- **Elevation** (3-tier rule): `shadow-xs` hairline lift · `shadow-sm` resting
  cards · `shadow-md` popover/raised tile · `shadow-lg` modal/menu · `shadow-xl`
  hover peak. Cool-tinted in light, deeper alpha in dark.
- **Z-index ladder** (reference via the `--z-*` tokens): `base 0` · `raised 10` ·
  `sticky 20` · `header 40` · `overlay 50` · `modal 55` · `popover 60` ·
  `tooltip 70` · `toast 80`. One ladder so a menu/tooltip opened inside a modal
  sits above it and toasts sit above everything.

---

## 11. Motion & atmosphere

- **Tokens**: `--duration-fast 120ms` (hover/color) · `-base 220ms`
  (tabs/dropdowns) · `-slow 420ms` (page fade, modal). Easing `--ease-out`
  (entering) / `--ease-in` (exiting). Use `.transition-token` for color/shadow
  micro-transitions; `.fade-up` / `.fade-in` / `.stagger` for entrances.
- `prefers-reduced-motion: reduce` collapses every animation to 1ms — **never**
  re-introduce motion with inline styles.
- **Atmosphere** (family signature, used sparingly so chrome recedes and content
  leads): `.app-header` (opaque neutral background + hairline), `body::before`
  aurora (very low-alpha gradient mesh), `.aurora-header` (header-local wash for a
  masthead the off-screen global mesh leaves flat — static, `pointer-events:none`,
  behind the header at z-0, dark-retoned), `.hero-glow` (auth/landing only),
  `.brand-gradient` wordmark, `.feature-tile` + `.feat-*` capability tiles.
- **Glass on outer shells only.** Apply `.glass` (`--glass-bg`) to shell surfaces
  — header rails, summary cards — never to reading, input, or code surfaces.
  Because the text sits over a translucent fill, re-verify it clears AA over
  `--glass-bg` in **both** themes (it is not a fixed-contrast token). Pair glass
  with a masthead aurora (`.aurora-header`) so the wash tints the shell — the
  global `body::before` mesh is anchored off-screen and does not reach it.

---

## 12. Primitive catalog — `src/components/ui/`

Compose pages from these instead of re-writing patterns inline.

| Primitive                                              | Use                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| ------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `Button`                                               | `default` (teal) · `accent` (orange CTA) · `outline` · `secondary` · `ghost` · `destructive` · `link`. Sizes `sm/md/lg/icon`. `loading` prop = spinner + disable + `aria-busy`.                                                                                                                                                                                                                                                                                                                                                                     |
| `Panel` + `PanelHeader`                                | canonical `surface` container (border + soft shadow). Default `card` keeps the family rounded-card treatment; `variant="workspace"` uses a tighter radius, flatter shadow, and soft header bar for dense Vault/file workspaces. `inset` (default) clips divided lists. For a `.card-hover` lift on rows inside a Panel, set `inset={false}`, re-round the end rows to the panel's selected radius, and stack the hovered row above its neighbours (`relative z-0 hover:z-10`).                                                                      |
| `WorkspaceSectionHeader`                               | shared cardless section anchor for Settings, Members, and Publish; uses a sentence-case H2, concise description, neutral hairline, and meaningful `TonalIcon` tone above a form or ledger panel, with an optional responsive metadata/action slot.                                                                                                                                                                                                                                                                                                  |
| `PageHeader`                                           | masthead: `font-display` title + muted subtitle + actions slot; `compact` is the Vault tool-page density, not a global heading reset.                                                                                                                                                                                                                                                                                                                                                                                                               |
| `WorkspacePageHeader`                                  | compact Vault identity row combining H1, canonical address, state, and actions without a landing-page hero. Its default bounded tool-row surface suits operational workspaces; Overview removes that surface and uses a bottom hairline so identity remains page-level above the first data panel.                                                                                                                                                                                                                                                  |
| `TonalIcon`                                            | small bordered icon chip for category or semantic scan cues. Content mapping: document/knowledge=`cat-1`, collection/people=`cat-2`, table/data=`cat-3`, file/guide/publish=`cat-4`, neutral/commit=`cat-6`; status uses `info/success/warning/destructive`. Color is always paired with a glyph and label, and whole header bands remain neutral.                                                                                                                                                                                                  |
| `VaultContextBadge`                                    | compact Vault identity marker using the shared `Box` glyph; name mode is human-readable sans, address mode is `akb://` mono and may expose a copy action.                                                                                                                                                                                                                                                                                                                                                                                           |
| `StatTile`                                             | labelled metric tile (big tabular numeral).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `Eyebrow`                                              | the `§ LABEL` mono coordinate label (`tone: muted/ink/spark`).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `CodeSnippet`                                          | copyable code block with a soft header bar (insecure-origin safe).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `Alert`                                                | tinted notice banner — `destructive/warning/info/success` on the `-soft` quads; assertive `role=alert` for destructive/warning, polite `role=status` otherwise; icon + text always.                                                                                                                                                                                                                                                                                                                                                                 |
| `Badge` / `RoleBadge` / status badges                  | pill tags; outline + `*-solid` filled semantic variants; role/doc/system tones.                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `VaultChip`                                            | flat tinted **monogram** tile for a vault — a quiet identity anchor, **not** a glossy avatar or a `feat-*` hero. Swatch is a deterministic `--color-cat-*` picked by `hashHue(name) % 6` (the shared FNV-1a from `lib/utils`, §7), so a vault wears **one color** wherever its name appears — Recent rows and the vault directory. Fill `color-mix(in srgb, <cat> 14%, transparent)`, use the small radius token; `sm` (`h-5 w-5`) rides inline in a row, `md` (`h-7 w-7`) anchors a directory row. `aria-hidden` — the readable name always leads. |
| `Input` / `Textarea` / `Select` / `Label` / `TagInput` | form primitives — pre-rounded, teal focus ring, `aria-[invalid]` hooks.                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `Dialog` / `ConfirmDialog`                             | overlay primitives; creation flows for documents, Vault files, and tables stay modal and preserve the surrounding workspace. `ConfirmDialog` surfaces a rejected `onConfirm` inline (`Alert`) and stays open for retry.                                                                                                                                                                                                                                                                                                                             |
| `Tabs` / `Tooltip` / `Skeleton`                        | segmented control / hint / visual loading placeholder. `Skeleton` is presentation-only and belongs inside `LoadingState`, not as a standalone status.                                                                                                                                                                                                                                                                                                                                                                                               |
| `LoadingState` / `InlineLoadingState`                  | accessible async feedback. `LoadingState` owns one atomic `role=status`, hides its layout-matched skeleton children from assistive technology, and is used for page/panel/ledger discovery. `InlineLoadingState` is reserved for brief transitions or non-blocking refreshes where a structural skeleton would be misleading.                                                                                                                                                                                                                         |
| `Logo` + `.feature-tile`/`.feat-*`                     | brand lockup + per-capability gradient tiles.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |

Shell: `Layout` (neutral `app-header` + responsive `AppSidebar` + content) and
`VaultShell` (location + content, collection explorer with an in-panel collapse
control, a boundary opener when closed, and the shared ⌘\ shortcut).

Member invitation uses one compact account ledger within `Dialog`, not a
two-column role console. Each row groups human name and contact on the left
with a neutral `MemberRolePicker` on the right, shared with the member roster.
Choosing a role selects that one account; it never writes access immediately.
Only the selected row shows its chosen role and a check, and choosing another
account clears the previous row. A quiet footer restates the person and role
before the explicit orange Invite action. Keep search/header and footer fixed
while only the account ledger scrolls. Existing members remain excluded;
search errors offer Retry rather than an empty-state claim. Pending invitations
disable search, role controls, clearing, and dismissal. No permanent role
explanation, duplicate selected-person card, or owner option belongs here.

The Publish route is a full-working-width, single-column public-link registry,
not a creation landing page. It shares Activity's thin 12–20px route gutter and
uses one workspace Panel so long lists remain scannable. A cardless
`WorkspaceSectionHeader` above the panel owns the warm publish glyph, link count,
total views, and Vault return action; the panel itself begins with policy and
continues directly into filters and the registry. Do not reserve a persistent
policy rail. Explain
the public/read-only boundary once in a compact policy line directly below the
registry header (`Public · Read-only · No sign-in required`), then expose
password, expiry, and view-limit state per link. Each ledger row carries a
stable, non-zero-padded tabular index so its position remains recognizable when
filters narrow the list. Search and resource-type filters appear only after the
registry exceeds eight links (progressive disclosure). Empty state copy sends
people back to a document, table, or file because publishing begins at the
source resource.

Activity follows the same single-column registry grammar as Publish but uses a
thinner route gutter so long subjects and paths retain working width:
one workspace Panel, a compact neutral ledger header with a neutral commit glyph,
and one short context line
instead of a page hero or persistent inspector. Its Git-backed ledger is newest
first and keeps subject, actor, primary path, change kind, short hash, and time
in each dense row. Author search and frequent-author Quick filters remain visible
for every loaded log instead of disappearing below a count threshold; the chips
wrap rather than clip on narrow widths.
The full route owns up to 50 results and tells users when the visible log is
capped; empty, loading, filtered-empty, and retry states retain the same panel
boundary so the workspace does not jump between states.

Search combines a quick-search modal with a dedicated refinement workspace.
On every route, the global trigger opens the existing modal for quick
lookup and document previews; its scope/query/kind carry into the full page.
On `/search` and `/vault/:name/search`, the common global title, location icon,
quick-search trigger and profile remain intact. A dedicated command row below
owns the URL-backed query form and explicit Search action. The compact
global trigger opens an independent quick lookup; opening or dismissing it must
not change the page's query or filters. The workspace uses the same cool-gray
`background` canvas and bounded `Panel` list as Vault Overview. A single
`max-w-6xl` frame aligns the query field and results panel, with the standard
12 / 16 / 20px responsive gutters. At `lg` and wider, the global location already
names the page, so the body H1 is visually hidden. Below `lg`, retain a small
Search text heading without an icon tile because the global location is hidden.

One bordered search field contains Vault scope, query, Search method, and the
quiet teal Search action. The full-page scope picker uses its `summary` variant:
All vaults, one Vault's name, or N vaults. Long names truncate inside a bounded
trigger; the existing menu keeps every selection visible and removable even
when the directory refresh fails. Quick search retains its existing inline
Vault chips. By meaning / Exact text options explain Semantic / Literal
behavior. Enter submits the same form as the integrated trailing Search action.

At an available workspace width of 45rem or more, scope / query / method /
submit share one row of 44px on desktop fine-pointer screens. Below 45rem, scope and method share the first
row, with query and submit below; this follows available container width rather
than the browser viewport. Query text is 16px in the stacked field and 14px in
the wide row. Scope names and selected counts cannot squeeze out the input.
Query clear, method, scope, and submit controls have 36px height on desktop
fine-pointer screens, retaining 44px on narrow/coarse-pointer screens. The entire
field shares one border and focus treatment. Keep the alignment frame's overflow
visible so its outer focus ring is not clipped; the padded viewport and results
panel own clipping and scrolling. Do not add a separate title toolbar,
context footer, or individual button outlines. The results panel follows with
a 12px gap.

There is no permanent refinement rail or resource-kind tab strip. A Result type
menu in the results panel header selects All content / Documents / Tables / Files
for Semantic search. The heading reads Results, or Exact matches for Literal
search, beside an honest result count. One Filters action opens the complete
refinement dialog. Collection, document type and tag controls stay inside that
dialog. It preserves independent Collection Apply, immediate metadata/state
changes, Literal options and Reset filters. Its body scrolls while its title and
Done action remain reachable. Escape returns focus to Filters. Active filter
chips remain removable above results when the dialog is closed, and removal
retains focus on a remaining chip or Filters.

Search owns its viewport and results scroll. The results panel follows content
height until the viewport fills, then scrolls below its fixed header. Result rows
use the same 14px dark semibold titles, teal resource glyphs, quiet dividers, and
16px panel inset as the existing workspace ledgers. A two-line excerpt follows
the title at 20px line-height; location, source type and compact metadata share a quiet line below.
Rows use 10px vertical padding. Filter dialogs use 16px insets, 14px titles and
13px form labels; their touch controls remain 44px.
Preview / Open occupies the trailing edge. Top match stays beside metadata.
Initial re-entry content shows recent queries, recent documents and suggested
searches inside the same panel, without a separate hero or nested outer card.
Keep the ready-state ledgers connected: each region has a compact, softly
filled `surface-2/60` header band, small semibold H3 label, and divided list rows
immediately below. Recent searches and Recently viewed share the upper row with
a continuous vertical boundary when the available workspace reaches 40rem;
stacked regions use a horizontal boundary. Omit absent ledgers. Recent items
retain their 28px tonal icon tiles in content-driven rows at least 48px tall. Suggested searches occupy a full-width
header band followed by three joined action cells at 40rem, or stacked cells
below it. Preserve wrapping labels and a visible forward arrow. The ready state
has no outer body padding: section bands and dividers reach the panel edges.
Section headers and list/action rows own a single 16px horizontal inset. Reserve
scrollbar space only when ready-state content overflows. Active pre-query filter
chips and notices keep their own 16px inset; searched results retain the normal
padded body and stable scrollbar gutter. Do not replace the bands with large
free-standing headings or separate suggestion cards.
No illustrative sidebar, invented facet totals, unsupported sort, or query
qualifier parser is added. Server contracts and saved URL state remain authoritative.
The shared multi-Vault picker lives inside the page query field, not in a second
scope-picker row above results. On a named Vault search route, an absent `v`
defaults to the route Vault; explicit `v=` selects All, and a comma-delimited
`v` retains a specific set through reload and browser history. The request uses
the existing repeated `vault` server predicate before ranking/limits.
The results canvas owns all empty, loading,
no-result, degraded, filtered-empty, retry, and
ranked-list states inside the same stable boundary. Its empty state reuses the
global panel's Suggested searches ledger, but real re-entry context leads when it is
available: user-scoped browser search history and recently viewed documents are
shown as connected ledgers, with inaccessible Vault history removed through the
existing Vault list. The history stores query/scope/mode and document identity
only—never result bodies—and silently disappears when browser storage is not
available. Semantic rows lead with a resource icon and linked title,
one focused excerpt, then location and source type/tags. Literal rows retain exact snippets,
body-relative line numbers and match counts. Stable result IDs and accessible
ranks preserve preview return focus. Optional backend
tags progressively add compact result badges and optional tag suggestions.
Tag entry remains available independently of loaded results. Indexed chunk headers and
markdown list markers are presentation metadata and are cleaned from semantic
previews, while Literal results keep their source text intact. Raw semantic
scores are ranking inputs, not percentages, so the UI never presents them as
confidence or relevance percentages. Filters are URL-backed server predicates:
source kind, collection (including children), document types, tags and archived
inclusion all re-fetch before the result limit. Document metadata filters target
documents only. Literal search uses document-body grep with optional regex and
case sensitivity; its exact counts are distinct from Semantic's top-K candidate
counts. Degraded empty responses never appear as a genuine zero-match. Confirmed
filter changes create browser history entries; pending requests retain the
previous ledger with explicit busy feedback and discard stale responses.
Document rows open the route-backed document preview described in the Document
workspace contract in both Semantic and Literal modes; table and file rows
continue to open their native resource routes. Closing with Escape, the close
control, backdrop click, or browser Back restores the exact ledger rather than
rebuilding the search from scratch. The preview's Vault link is the explicit
exception: it exits the result context and opens that Vault Overview.
The global app-header search is a real semantic search surface rather than a
form that immediately redirects to this route. Its field-shaped trigger opens
an accessible, header-attached command panel rather than a small centered
modal. The panel may grow to 96rem while retaining an 8–16px viewport gutter;
its strongly bounded query field leads into dense Suggested searches or Top
matches ledgers. Results expose source, Vault, path, and one line of context,
but never present raw semantic ranking inputs as percentages. The labelled
combobox auto-focuses, announces loading/result states, supports arrow-key
selection and Enter, closes with Escape, and returns focus to its trigger.
Only the result ledger scrolls on short viewports, leaving the query, filters,
close control and advanced-search action reachable. Arrow-key selection keeps
the active result in that ledger's viewport without scrolling the workspace.
The query field visibly includes the current search scope on every route:
up to two removable Vault-name chips and a chevron / `+N` scope disclosure
(All vaults when no individual scope is selected). Its
name-filterable checkbox list can select any number of accessible Vaults without
discarding the query or kind. The current route's Vault is labelled
separately from the selected search scope. The list is bounded and scrollable;
keyboard users can type a filter, use arrows and Enter to toggle, or Escape back
to the scope trigger without closing search. Loading failures offer local retry,
and unavailable directory entries are never synthesized from browser history.
A query matching accessible Vault names may offer up to five explicit Add Vault
suggestions below the field. Selecting one consumes that query as a Vault chip
and returns focus to the input; ordinary typing never changes the search scope.
The picker remains available to find names beyond those suggestions. Do not
implement GitHub qualifier syntax implicitly or turn resource search text into
filters without a deliberate selection. Recent-query history matches the exact
selected Vault set regardless of selection order. Full-page searches with an
advanced Collection restriction are not recorded in the legacy history format
that cannot preserve that restriction.
A compact row below exposes All / Documents / Tables / Files so people can set
intent before entering a query. The panel then shows recent queries for the
selected scope beside recently viewed documents in that scope, followed by
the shared suggestions. Recent document history is browser-local and must be
filtered through the current accessible Vault list before rendering; either
history block disappears cleanly when no valid entries exist. The source choice
persists into the result ledger, requests a server-filtered result set and carries
into the advanced-search URL. If the selected kind has no matches, the stable empty state provides a
`Show all results` recovery action rather than silently resetting the choice.
Selecting a document opens the same route-backed preview over the launching
page; tables and files go directly to their native resource. The full Search route remains
an explicit advanced-search destination for Literal mode, Vault scope, and type
filters; opening the search panel by itself never changes browser history.
The app header is the quick-search entry; Collection overflow instead scopes
the server-backed sidebar name search. The Vault menu has no duplicate search control.
Header openings default to the route's Vault, or all accessible
Vaults outside a named Vault route. A manual scope change remains in effect while
the panel is open and immediately invalidates old results; empty results never
silently expand the scope. An explicit `Search all vaults instead` action does.
Clearing recent queries affects only that user's matching search scope.
Account or route Vault changes reset the panel's query and results.
`Continue in search page` carries the query and content kind to the selected
scope's existing Search route. Both search scopes respect the app-level
unsaved-resource navigation guard before opening results or the search page;
document preview dismissal resumes its originating quick-search session with
query, Vault scope, kind and selected result intact. The search focus scope is
suspended during preview/edit, never stacked behind it. Page-launched previews
return to their result ledger. Promotion/account changes invalidate the handoff.

_Roadmap primitives_ (high-drift inline patterns being extracted): `IndexRow`
(numbered list row), `ToggleGroup`/`ToggleChip` (segmented selection),
`MetaList`/`MetaItem` (rail `dl`), `InlineCode` (single-token mono chip). Until shipped, match the
existing inline pattern and flag for extraction.

### Personal notification ledger

Personal notifications share query/mutation ownership and resource navigation,
but the header's approved Compact dropdown is distinct from the full inbox.
The bell anchors a nonmodal 404px Popover at every viewport width, bounded by
an 8px viewport inset. Let its height follow content, capped at 40rem and the
available viewport height; the feed scrolls while header and footer remain
visible. Do not add a category rail, fullscreen mobile shell, transparent
overlay, scroll lock, or focus trap. Outside actions work on their first click.
Keep the same mounted controller and surface when the viewport changes.

The compact header is 56px minimum: title, plain global unread text and two
quiet icon controls (Mark all notifications read / Close). No large Bell tile,
count pill, or separate text CTA. All / Unread are horizontal underline state
tabs; compact queries include every event category. The state is a server
predicate before pagination, not a local filter of one loaded page. Category
filtering belongs on the full page. Initial focus goes to the selected state
tab, not a tooltip-bearing header action, so the first Escape closes the panel.

Compact rows are a flat list divided by quiet hairlines, not individual cards.
Use a plain 16px event glyph, a 14px/20px title and 12px/16px event, Vault and
time metadata beneath it, with 12px vertical padding. Unread uses a heavier
title and a small trailing dot; the labelled dot control marks read. Read rows
have a check control revealed on pointer hover, keyboard focus and coarse
pointers, labelled to mark unread. These controls stay focusable while busy,
with aria-disabled and guarded handlers. If marking read removes a focused row
from Unread, focus its surviving neighbor or the Unread tab. Never invent
per-category counts, actors or role details from unavailable data. Link and
description IDs remain distinct between the panel and page.

Navigable compact titles retain foreground with teal hover/focus; notice-only
rows have neutral titles, Notice only metadata, no fake navigation and no row
hover fill. Read actions remain independent of resource navigation. The compact
footer is one 48px band: View all notifications on the left, a tooltip-labelled
Watched documents settings icon on the right. View all preserves read state
with category=all. Match the approved Lucide outline glyphs at 16px and 1.7px
stroke: FilePenLine / ArrowRightLeft / UserRoundCheck / Archive / Trash2 for
updated / moved / access granted / archived / deleted; CheckCheck / X /
Settings2 for header and footer actions. Ownership changes use UserRoundKey;
KeyRound remains reserved for access changes. Desktop fine-pointer header/footer
controls are 32px and row read controls are 24px with a 1px top inset. Keep
44px targets on small screens and coarse pointers. The header bell uses the
same stroke and a 5px unread dot, not a numeric badge; keep the exact global
count in its accessible name and the panel header. Empty-state glyphs are 24px.
Keep long titles wrapping, never fixed-height or clipped.

The full page keeps its single compact header aligned to a 56rem ledger,
visible Watched documents action, All / Documents / Vault access underline
category tabs and independent Unread only checkbox. Categories are server
predicates before pagination, with unknown support shown as a recovery notice.
Its dated Today / Yesterday / Earlier groups, row cards with TonalIcons,
per-row read menus and header Mark all overflow remain available for detailed
review. Retention information belongs only at the full ledger's foot. Mark all
uses the observed global snapshot in either view. Unknown counts show loading
or unavailable feedback, never claim zero; pending actions retain focus and
prevent duplicate writes.
The app-header notification and account controls use content-sized, non-shrinking
slots, never share a fixed account-width box. Account names stay visible from
`sm` (bounded only for unusually long names); smaller screens use the avatar
with the full identity available in its labelled account menu.

### Workspace search-update status

- The header, Vault Overview badge and Settings Operations consume the same
  account-scoped observation owner. Foreground identity and directory proof
  precede private status; revoked rows disappear immediately. Refresh is a
  deduplicated GET observation, not retry, reindex, or a mutation.
- `PendingIndexingBadge` is passive, content-sized, semantic text with a small
  progress glyph and tabular count. The global header owns polite announcements;
  Overview uses the same badge scoped to its own Vault without a second live
  region. Hide zero/unknown-only totals rather than showing a persistent status
  control. `N+` means a known pending-chunk subtotal, explained in both the title
  and accessible text; it never mixes units or counts affected Vaults.
- Detailed stage observations live only in Vault Settings → Operations through
  `SearchStatusStages`. Keep stage units, pending, retry subsets, and
  stopped/final-retry distinctions separate. Unknown configuration is not an
  inferred pause, and legacy historical failures are not current-Head failures.
  No progress percentage, dense-search readiness, or save-success claim may be
  derived from queue counts.
- Home has no status rail, summary-card row, or additional processing notice.
  Its optional floating connection guide and cardless inventory summary remain
  independent of indexing observations.
  Do not introduce a global status modal or a mobile account-menu entry.

### Loading-state contract

- Initial page and panel discovery keeps the final outer shell, masthead, rails,
  and major content geometry in place. Use a layout-matched skeleton inside one
  `LoadingState`; never return `null` or replace a whole page with a centered
  loading word.
- A refresh, filter change, or background revalidation preserves the last
  successful content. Mark its owning region `aria-busy` and use
  `InlineLoadingState` near the initiating control; do not blank the ledger or
  block unrelated navigation.
- Loading, empty, error, and ready are distinct states. A failed initial request
  replaces its skeleton with a recoverable `Alert`; a failed background refresh
  keeps the prior content and adds an inline error with retry where practical.
- Skeleton dimensions approximate the final content at every breakpoint so
  async completion does not cause avoidable layout shift. Skeleton blocks are
  decorative, contain no fake readable copy, and inherit the global
  reduced-motion rule.

---

## 13. Accessibility floor

| Rule                          | Contract                                                                                                                             |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| **Contrast**                  | text ≥ 4.5:1, large/UI ≥ 3:1, in **both** modes. Tokens are pre-verified — re-verify when you adjust one.                            |
| **Color not the only signal** | pair every status color with an icon or text label.                                                                                  |
| **Focus ring**                | every interactive element keeps the `focus-visible:ring-2 ring-ring ring-offset-2` pattern (icon buttons included). Never remove it. |
| **Icon-only button**          | `aria-label` required + `<Icon aria-hidden />`.                                                                                      |
| **Labels**                    | every input has a visible `<Label>` or an `sr-only` label; placeholder is not a label.                                               |
| **Form validation**           | `noValidate` forms with the app's own copy, never browser bubbles. Each invalid field gets `aria-invalid` and a message under it via `aria-describedby`; focus the first invalid field on submit. A new password shows its rule up front and has a confirm field. Form-level server results use one `Alert` (info for success, destructive for failure). |
| **Async / loading**           | Use one `LoadingState` per async boundary (`role=status aria-live=polite`); preserve successful content during refresh, mark its owner `aria-busy`, and surface errors with `Alert`. |
| **Destructive action**        | `ConfirmDialog`, never `window.confirm()`.                                                                                           |
| **Reduced motion**            | respected globally — don't override.                                                                                                 |

---

## 14. Anti-patterns

- ❌ Raw hex / `hsl()` islands in components (use tokens; the guard blocks hex).
- ❌ New arbitrary `text-[Npx]` / `leading-[…]` (use the scale / nearest step).
- ❌ `/opacity` or `color-mix` as a _state_ (use `surface-hover/active/selected`).
- ❌ A second marquee orange CTA, or orange as interactive **text**.
- ❌ `bg-accent/10` for "selected" (use `surface-selected`).
- ❌ Color as the only signal; `.toUpperCase()` on user-facing copy.
- ❌ Sibling lists aligned differently (one `items-baseline`, one `items-center`)
  — parallel lists share one vertical-alignment + row grammar.
- ❌ `rounded-*`/`shadow-*` bare values (use the token scale).
- ❌ `bg-foreground text-background` slab (the guard blocks it).
- ❌ `window.confirm()` / `alert()`; placeholder-only labels; removed focus rings.

---

## 15. Building a new page

1. Read this file.
2. `PageHeader` for the masthead → `Panel` / `PanelHeader` for sections.
3. Compose from the primitive catalog (§12) before writing inline markup.
4. Colors/radii/shadows from tokens only — teal for interactive, **one** orange
   CTA, semantic + icon for status, `surface-selected` for current.
5. Loading/empty/error are three distinct states; secrets + async use `role=status`.
6. Run the gate: `npm run design:check && npm run typecheck && npm run lint && npm run test`.

### Audit refinements (2026-10-14)

- The no-selection Vault workspace is a usable directory, not an onboarding
  hero for returning users. Name filtering, favorites, ownership, direct links,
  and progressive reveal remain usable without the sidebar. A genuinely empty
  account gets one first-Vault action and an invitation alternative.
- Overview prioritizes Collections. Its activity and commit-history sections
  occupy a right column from 76rem of actual content width; below that they follow
  the directory, sharing two columns from 42rem.
- Guide preview uses one outer panel and a quiet divider for metadata; do not
  add another framed card around the rendered body.
- Search keeps title/excerpt/location-and-metadata hierarchy, with at most two
  excerpt lines. Preserve the full document in preview, not in the result row.
- Narrow editor toolbars keep every command mounted in a horizontally
  scrollable row and offer an explicit expand/collapse control. Keyboard
  roving focus, selection, and Visual/Markdown state must survive expansion.
- Public document attribution sits below its title. Optional classification
  uses a native disclosure, not a permanent metadata column. Authored headings
  stay intact to preserve meaning and anchors.
- Public-link lists progressively reveal 30 loaded rows; distinguish display
  limits from server pagination. Availability stays primary, type/delivery are
  subordinate, and the technical address is available on request.
- Keep the default light wordmark gradient, but use the foreground token for
  its dark-mode text: a dark teal gradient is not readable against slate.
