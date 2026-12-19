# PowerCore Chrome — panels & scrollbars

**Rule (locked):** PowerCore product UI must feel like Cursor / ChatGPT chrome —
rounded elevated panels and thin dark scroll thumbs. Anything that looks like a
1990s Windows / DOS toolkit (white arrow scrollbars, sharp square boxes, classic
checkbox X) is out of scope for ship.

## Layout (locked)

- Every elevated panel has a **fixed default height** (`height=` / `--pc-panel-h-*`).
- Panels **do not overlap** and do not fight siblings for space by default.
- Expansion is **opt-in** (one expanding panel at a time). Until expanded, keep the default size.
- Canvas-hosted rounded panels never report a natural height — always pass `height=`.

| Panel | Default constant |
|---|---|
| Message composer | `PANEL_H_MESSAGE` (56px) |
| Conversation | `PANEL_H_CONVERSATION` (220px) |
| Lists / trees | `PANEL_H_LIST` (220px) |

Vincent treats conversation as the primary region (grid weight + height fill)
and keeps the composer as a slim footer. Per-reply actions use
`PowerCoreChromeButton(..., ghost=True)` so icons sit on the elevated surface
with no white ttk tile. Live answers stream via ``POST /v1/rotator/ask/stream``
(NDJSON deltas).

## Reference

| Surface | Implementation |
|---|---|
| Tk / Vault panels | `tray/powercore_chrome_widgets.py` → `PowerCoreChromePanel` |
| Tk / Vault scrollbars | `PowerCoreChromeScrollbar` (no arrows) |
| Tk buttons / checks / radios | `PowerCoreChromeButton`, `PowerCoreChromeCheck`, `PowerCoreChromeRadio` |
| Tokens | `design/powercore-chrome.tokens.css` (`--pc-radius-*`, `--pc-scroll-*`) |
| Shared hex / radii / heights | `tray/powercore_chrome.py` |

## Do

- Wrap conversation, lists, and elevated surfaces in `PowerCoreChromePanel(..., height=PANEL_H_*)`.
- Use `set_expanded(True)` only when the operator opts in (or for a single primary list region).
- Use `PowerCoreChromeScrollbar` (or webkit / `scrollbar-color` tokens) for every scrollable region.
- Scroll **track** must contrast on elevated panels (`--pc-scroll-track` ≠ `--pc-bg-elevated`) so the gutter spans the full pane; the thumb alone is not enough.
- Thumb / track drag must reach the **end** of the content (`moveto` through `1 - span`; no fake span floor) — see UX PX-038.
- Prefer rounded accent buttons over square ttk chrome for primary CTAs.

## Do not

- `pack(..., expand=True)` on two sibling panels that can crush each other
- Panels without an explicit default height
- `ttk.Scrollbar` / native `tk.Scrollbar` with arrow buttons and light troughs
- Sharp 0-radius panels for elevated content
- Classic Windows checkbox / radio / 3D bevel chrome (use accent chromatic toggles)

## Related

- Dropdowns / menus: [powercore-chrome.dropdown.md](powercore-chrome.dropdown.md)
