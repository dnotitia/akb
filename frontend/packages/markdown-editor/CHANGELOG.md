# Changelog

## Unreleased

- Render a link whose destination falls outside the link policy without an
  `href` in the editor and viewer. The policy allows relative URLs and the
  `http`, `https`, `mailto`, `tel`, and `akb` schemes; protocol-relative URLs
  and every other scheme are refused, including mixed-case and
  whitespace-split spellings. The link text and canonical Markdown are
  unchanged, and clicking such a link in the editor no longer opens it.
- Pin KaTeX 0.18.10, the newest non-deprecated release inside the peer range of
  `@tiptap/extension-mathematics`, so a Git dependency can be prepared with
  npm. GHSA-238p-pmpm-9mq7 affects releases before 0.18.2, and no advisory
  affects 0.18.2 or later.
- Build `dist` in `prepare` by running TypeScript and the public API check
  directly. Preparing the Git dependency no longer starts pnpm or installs the
  AKB frontend workspace, so the consumer's own Node version applies.

- Keep section-toggle widgets attached to their own headings during visual
  heading-level and anchor changes. Editor-owned heading node views preserve
  live controls without cloning content or changing serialized Markdown.

- Add a source-isolated before-content viewer slot and per-heading
  level normalization for canonical document-title layouts.
- Add footnote references and multiline definitions to the shared schema, with
  isolated viewer numbering and return links that never enter serialization.
- Add section-toggle slots and presentation-only section folding. Explicit target
  reveal and bounded text finding open ancestors before navigation. Presentation
  decorations are scoped to the current document during content replacement.

- Add optional viewer-only code/image toolbar slots, code folding and bounded
  literal-text search decorations. Reading controls and matches never enter
  authored Markdown, editor history or serialized output.
- Export `findReadingTextMatches` for products with a separate raw-text view.

## 0.17.1

- Decode escaped braced person identities for exact resolver lookup and preserve
  authored canonical reference tokens through repeated parse/serialize cycles.
- Serialize current token text in callbacks and React state so stale reference
  attributes do not replace user input or undo/redo history.

## 0.17.0

- Expose revision- and session-checked Source range updates with stale-target,
  read-only, composition, and inactive-mode rejection results.
- Add Source selection/history state and mode-aware undo/redo commands, including
  keyboard shortcuts, while keeping the shared toolbar mounted and disabling
  WYSIWYG-only controls in Source.
- Add `sourceContextKey` so products can invalidate deferred Source edits when
  reusing an editor for another document or commit; document the public API.
- Preserve exact Source spelling and undo history when a controlled host echoes
  canonical Markdown after switching to WYSIWYG.
- Rebase Source on visual edits made before controlled Markdown echoes, including
  delayed echoes from an earlier Source apply.

## 0.16.1

- Preserve escaped punctuation in image alt text across parse and serialize
  round trips.
- Keep resolved reference titles and runtime routes out of authored Markdown
  while displaying accessible labels in the editor.
- Preserve canonical reference marks when parsing their HTML representation.
- Include links (also resolved asynchronously), resolved references, task
  checkboxes, and scrollable code blocks in the editor's keyboard traversal.
- Keep slash and reference menu scrolling correct when options use a different
  offset parent, and keep the slash menu within surrounding dialogs.

## 0.16.0

- Add `MarkdownLocaleProvider` with package-owned English and Korean common UI
  copy. Hosts choose the locale; standalone usage defaults to English.
- Localize toolbar, Source mode, link, table, image, upload, slash, reference,
  task, code, and resource-state UI without changing canonical Markdown.
- Preserve editor identity and active UI state when locale changes, including
  open menus, pending search requests, and in-progress uploads.
- Remove common per-feature labels/messages and duplicated AKB copy. Keep
  product-owned search prompts, custom controls, adapter errors, and style
  options at the host boundary.

## 0.15.0

- Close the public editor boundary around the package-owned
  `MarkdownEditorHandle`; raw Tiptap editors, `EditorContent`, editor
  factories, and engine-only serialization helpers are internal.
- Keep lower-level React composition, commands, state, source/WYSIWYG
  synchronization, uploads, and target/reference resolution available through
  package-owned contracts.

## 0.14.0

- Make WYSIWYG updates from the core and React editor hooks return canonical
  Markdown without Tiptap's terminal continuation paragraph while keeping
  Source edits raw for authoring-preservation workflows.
- Add public content attributes/classes, viewer heading ids and level offsets,
  table scroll layout, image referrer policy, and editing-surface autofocus
  options so products do not need editor-engine DOM manipulation.
- Move AKB editor and viewer integrations onto the shared public rendering and
  synchronization contract, preserving target resolution and draft behavior.

## 0.13.0

- Add one shared Markdown block renderer for editor and viewer surfaces, with
  nested task-item semantics and common-language code highlighting.
- Keep supported and unsupported code fences readable without changing their
  canonical language, content, or serialized Markdown.
- Expose `MarkdownCodeOptions` so products can provide accessible code-region
  copy while the shared surface owns keyboard-focusable scrolling semantics.

## 0.12.0

- Parse and serialize the existing `@username`, `@{unsafe username}`, and plain
  issue-ID reference syntax through the shared Markdown schema.
- Add product-owned stored-reference resolution for display names and runtime
  routes without changing canonical Markdown or editor history.
- Connect the same reference presentation to `MarkdownEditor` and
  `MarkdownViewer`, preserving unresolved, escaped, link-label, and code text.

## 0.11.0

- Add the public `MarkdownSurface` image renderer shared by editor and viewer
  consumers, with canonical target/alt/title preservation and aspect-ratio-safe
  runtime sizing.
- Add common loading, inaccessible, and browser decode-failure states with
  product-provided labels and class names.
- Add resolver `release()` and `refresh()` lifecycle hooks so object URLs and
  grant-bearing image URLs are cleaned up or retried without changing Markdown.
- Normalize image-only viewer bodies and keep the terminal editor paragraph out
  of serialized Markdown.

## 0.10.0

- Add the common `@` reference menu with product-owned person, issue, document,
  and file candidates, grouped rendering, keyboard/pointer selection, ARIA
  state, loading/empty/error states, cancellation, stale-response handling,
  and IME/read-only/code/link guards.
- Insert people and issues as product-provided plain text while inserting
  document/file candidates as canonical Markdown links; runtime or signed URLs
  are never introduced by the package.
- Add the public reference adapter/options contract and the React hook bridge
  for changing product context without replacing the editor instance.
- Document the pnpm 11 exact `allowBuilds` bootstrap required before the first
  full-SHA Git subdirectory install, so `prepare` can produce the public
  `dist` exports for frozen consumer installs.

## 0.9.0

- Add the shared ten-command slash menu with localized filtering, keyboard and
  pointer selection, ARIA state, viewport/clipping-boundary placement, active
  option scrolling, Escape handling, and IME/read-only guards.
- Add the shared task-list command to `MarkdownCommands`, state, toolbar, and
  slash menu while keeping formatting ownership in the package.
- Replace the obsolete `onSlash` callback with the public slash menu options.

## 0.8.0

- Add the shared image upload surface for file selection, standalone image
  paste, drop, serial progress, cancellation, partial outcomes, retry, and
  read-only handling.
- Map insertion and replacement through ProseMirror selection bookmarks so
  edits and cursor movement during an upload do not move the target.
- Add product-owned upload context and asset lifecycle callbacks while keeping
  validation, storage, retention, and draft policy outside the package.
- Add `MarkdownCommands.replaceImageAt` and progress callbacks to
  `uploadMarkdownBatch`.

## 0.7.0

- Add position-based image alt and body-delete commands. Each operation targets
  one Markdown image occurrence and forms its own undo step.
- Add shared per-image edit, optional replace-callback, and remove controls to
  `MarkdownEditingSurface` and `MarkdownEditor`, with product-provided labels,
  target policy, and styling.
- Normalize parsed top-level images and retain an editable paragraph in the
  shared editing surface; image removal leaves the referenced bytes to the
  product's attachment policy.
- Ignore product-owned runtime link attributes in the editable DOM so target
  resolution does not turn into Markdown document changes.

## 0.6.0

- Add the shared WYSIWYG / Markdown Source editing surface. It keeps one editor
  mounted across mode switches, preserves unchanged selection and undo state,
  and reports Source edits through the existing Markdown change contract.
- Export `serializeEditorMarkdown` so products can persist the same canonical
  Markdown body that the Source surface synchronizes.
- Add public table commands and command state for GFM insertion, selected-cell
  row/column edits, table deletion, and continuing in the paragraph below a
  specific table.
- Add the common toolbar insertion control and table-local editing controls to
  `MarkdownEditingSurface`, with product-provided labels and styling.
- Keep table edits, undo, and Markdown serialization on the existing schema and
  editor history so headers, cell contents, and row/column order round-trip.

## 0.5.0

- Move document/file search UI, async states, result selection, and cancellation
  into the shared link popup and toolbar.
- Replace the product-owned `searchSlot` with `searchAdapter`, `searchContext`,
  and product-provided search labels and styling.

## 0.4.0

- Add the shared link command/state contract and accessible React link popup.
- Preserve selection and editor focus through link insert, update, remove,
  cancel, and URL validation flows; accept product URL policies and existing
  search adapters through explicit options.

## 0.3.0

- Add the shared default Markdown formatting toolbar with active/disabled state,
  selection-preserving pointer controls, and roving keyboard navigation.
- Expand the public command/state contract for headings, marks, lists, blocks,
  horizontal rules, and history controls.

## 0.2.0

- Preserve canonical document, standalone File, and document Attachment targets through image/link Markdown editing.
- Add product-neutral upload batch outcomes and runtime-only target resolution for editor/viewer surfaces.

## 0.1.0

- Add the shared Tiptap Markdown editor/viewer core and conformance contract.
- Add CommonMark/GFM, math, Mermaid fence, raw HTML, and MDX preservation coverage.
- Document React 19 consumer compatibility and external browser/conformance verification.
