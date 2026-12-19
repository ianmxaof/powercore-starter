# PowerCore chat UI defaults

Shared UX contract for Vault Vincent and PC-Notes assistant surfaces.

## History rail

- Collapsible left rail listing recent chats (title truncated to **48** characters).
- Chevron control toggles rail visibility; expand/collapse and **rail width** persist in
  `%LOCALAPPDATA%\PowerCore\chat\ui.json` (`history_expanded`, `history_width`).
- Drag the sash between the rail and the chat column to resize; width restores next session.
- Recency buckets: **Day** / **Yesterday** / **Weekly** / **Monthly (last 30 days)** / **Older**.
  Bucket headers are labels only (not selectable); only chat rows open a conversation.
- Each chat row shows **archive** (`⬇` / restore `↑`), **export** (labeled chip or `⇪`), and **delete** (`×`)
  on the right. Export opens a native Save As dialog (markdown) without closing Vault —
  including assistant **Thinking** blocks when stored on the message.
  Archive soft-hides into an **Archived** section; delete removes the chat from disk history.
- Icon chrome uses short hover tooltips (`Copy`, `Export`, …) via `bind_chrome_tooltip`.
- **Mouse wheel** over the rail scrolls the chat list (not the conversation / composer).
  Cross-app rule: `design/powercore-ux.preferences.md` → **PX-001**.

## Chat / Ask split

- Conversation (completion) and Ask (composer) sit in a vertical sash split.
- Drag the border between them to resize; **composer height** persists as `composer_height`
  in the same `ui.json`.
- Hub side-panel Ask: drag the sash above the composer to resize the chat box;
  height persists as Hub `composerHeight` (PX-091).
- **Send** must stay visible at the product’s default window size (pack Send before the
  composer Text; see **PX-026** / **PX-027** in `design/powercore-ux.preferences.md`).
- Tray Chat density is **compact** (PX-049): single newlines between turns, minimal
  Text tag spacing, so more of the completion fits in the small panel.

## Sidebar / side-panel Ask (Leo layout)

Narrow Hub / browser side panels follow **PX-030**: composer pinned to the bottom,
scrollable transcript above, user bubble right / assistant text left + Copy (and
Fork/Redo when history is durable). Settings gear opens **shared** custom
instructions (PX-031) — not a surface-local prompt store.

Empty state shows 4 clickable suggestion chips (reshuffled each time the
transcript goes empty — including on New chat), ranked first from cheap local
tab signals (offer-link / image / video counts, pagination — never Vault/an
LLM) and padded from a ≥12-entry catalog; a click fills the composer, it does
not auto-send. On a chrome:// page or when the page-tools inject fails, chips
fall back to the catalog alone. The old static hint paragraph is gone — the
empty pane is chips (+ an optional one-line host name) only. On completing a
turn, Hub upserts the chat into the shared history file (`source: "hub"`) via
the daemon's `/v1/chat/history/*` routes (thin wrapper over
`chat_contract.history` — Hub has no local file access), and on panel load it
hydrates whichever chat is already `activeChatId` there, same as Vault/
PC-Notes would.

Settings gear also has a paginated **Previous conversations** list (10/page,
bucketed Today/Yesterday/…/Archived like Vault's rail) with the same
archive/restore, export, delete row actions as Vault's Chats rail, bridged
over the same `/v1/chat/history/*` routes. Export is Save As — there is no
documented shared "PC-Notes folder" (PC-Notes points at an arbitrary
user-chosen folder, like an Obsidian vault), so Save As doubles as the
"export to PC-Notes" path: point the dialog at wherever PC-Notes is already
watching. **Export all** (header chip) downloads one zip of every chat as
markdown via `GET /v1/chat/history/export-all` (active chats at zip root;
archived under `archived/`; Thinking included).

## Per-reply actions

Under each assistant turn:

- **Copy** / **Fork** / **Redo** — always-visible action chips under the reply.
  Hub uses a Notes-matching SVG **fork** icon chip (`pc-icon-btn`) next to Copy;
  Vault Tk uses glyph chips (Text tags — not nested window embeds; those vanish
  inside Canvas-hosted Chat on Windows). Hover tips apply. Fork opens a sibling
  chat through that turn (`POST /v1/chat/history/{id}/fork` on Hub).
  Hub click feedback: Copy/Fork briefly show ✓; Redo shows a mid-paced spinner
  while truncate+resubmit runs (PX-102).
- **Timestamp** — relative time (`now` / `5m ago`) beside Copy when the message has
  `at` (ISO). Hub shows it next to the Copy control; Vault Vincent shows it on the
  action row.
- **Hub attachments** — composer accepts PDF, images, `.txt`, and `.md`. Click the
  pending chip (not ✕) for an in-panel lightbox preview; Esc closes (PX-103).

## Open tabs (Hub Vincent)

- Tab switch and close must stay clickable while a completion is generating.
- Park in-flight sessions in memory; finishing a parked turn persists into that chat
  id without stealing the visible tab.
- Close × is its own button (not nested inside the tab title button).
- **Rename:** double-click a pill → inline edit (Enter commits, Escape cancels).
  Renamed titles stay locked against the auto heuristic until cleared (empty rename).

## Chat titles

- Prefer a coherent assistant heading/paragraph over a bare `/run <skill-id>`.
- Other slash commands become `Verb: rest` (e.g. `/search quantum` → `Search: quantum`).
- Strip chatty openers when enough substance remains. Truncate to 48 chars.
- Export stem (zip / Save As): `pc-{uid8}-{YYYY-MM-DD}-{semantic-brief}` — never the skill id.

## Find previous chats

- Hub Settings → Previous conversations has a search field; Vault Vincent Chats rail
  has the same. Backed by `GET /v1/chat/history/search?q=` (title + full
  message body; multi-word = AND). One-line Hub field; match snippets under titles.

## Instruction sets (paginated)

- Gear shows one **Custom instructions** field. ‹ › flips pages of
  `instruction_sets` in shared rotator prefs (`instruction_set_index`). No set
  label and no second system-override box in the gear UI. Compose reads the
  active `custom_instructions` (and any stored `system_prompt_override` if
  present from older prefs).
- Machine index (not gear chrome): each set may carry `when_hints`, `domains`,
  and `stats` for the Vincent route sibling decide
  (`vault/rotator/instruction_set_route.py`). Shadow/live prefs default
  shadow-on / live-off. Suggest improvements land via Hub confirm chip →
  `POST /v1/vincent/instruction-sets/suggest-ack` only.

## Page focus (Hub)

- Header icon cycles **current tab → all tabs → no tabs**. Same glyph; pip count
  / slash marks the mode. Persisted as Hub `tabFocusMode`.

## Product upsell toasts (PX-075)

- Slow-cadence micro-toasts cycle PowerCore store products (Hub modules,
  Rotator, Research Desk, Text Expander, …). Cadence state:
  `ui.json` → `upsell_toasts`. Catalog: `design/powercore-upsell-toasts.json`.
- Hub: `/v1/upsell/toast` + `/v1/upsell/toast/ack`. Skip pitches for owned
  product ids. One toast at a time (PX-016). Vincent ⚙ → **Product tips**
  toggles `upsell_toasts.enabled`. Dismiss snoozes ~24h and advances.

## Send keys

| Key | Action |
|-----|--------|
| **Enter** | Send message |
| **Shift+Enter** | Insert newline in the compose box |

While generating, Hub Vincent morphs the Send control (↑) into **Stop** (■) in
the same spot (PX-085) — click aborts the live ask. Enter does not Stop.

Keys still apply; Vincent does **not** show an on-screen key hint or hop/via status under the composer. Progress (“Thinking…”) and the reply live only in the conversation panel.

## Markdown subset (Tk Text tags + Hub HTML)

Parser: `parse_markdown_subset()` in `markdown_subset.py` (Hub twin:
`pcHubRenderMarkdownSubset` in Browser Hub `gallery.js`).

Preview markdown (lite) — what models should emit (see `prompt_core.md`):
paragraphs with blank lines between ideas, `-` / `1.` lists, sparse colored
headings, bold / italic / code, fences, quotes, pipe tables for comparisons,
and http(s) links. After every ```mermaid fence, one line with
[Open in Mermaid Live](https://mermaid.live/). Browser Hub Ask also draws SVG
from those fences (vendored mermaid) in a fixed viewport with Graph/Source
toggle and zoom/pan (PX-084). No decorative `***` / HR chrome.
Ask (Hub): completions ~28px inset; composer ~12px so the chatbox sits nearer
the panel edge; quiet cyan accents on nav/header/composer borders. Hub HTML
uses ~16px block gaps + ~1.55 line-height (document rhythm — PX-071).

| Tag | Meaning |
|-----|---------|
| `text` | Plain body text and newlines |
| `h1` / `h2` / `h3` | ATX headings (`#` … `###`) — colored (cyan / violet / soft cyan) |
| `bold` | `**…**` |
| `italic` | `*…*` or `_…_` |
| `code` | Inline `` `…` ``; Hub/Search Answer: tap the grey chip to copy (PX-108) |
| `code_block` | Fenced ``` blocks (fence lines omitted from visible text); Hub/Search Answer show a one-click copy control on the block (PX-104) |
| `quote` | Consecutive `>` lines coalesced into one block; same one-click copy control (PX-104) |
| `list` | Unordered `-` / `*` (rendered with a bullet) |
| `olist` | Numbered `1.` / `2.` lines |
| `table` | GFM pipe table (header + `---` separator + rows) |
| `link` | `[label](https://…)` or bare `http(s)://…` — cyan; non-http schemes dropped |

Unclosed fences do not raise; trailing content is treated as a code block.

## Developer unlock

When `POWERCORE_ENTITLEMENT_DEV` is `1`, `true`, or `yes`, Vincent shows the full chat body (no Ops Core upsell).

## Shared favorites / sticky

Favorites and the last sticky fixed model live in `%LOCALAPPDATA%\PowerCore\chat\prefs.json`
(see `prefs_schema.md`). Vault Vincent and PC-Notes must read/write that file so
favorited models stay aligned across PowerCore chat products.
