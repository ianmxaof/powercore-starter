# PowerCore Chrome — typography lock

**Default** primary UI type for every PowerCore branded product: **Inter-class**.

## Locked stacks

| Role | Preference order |
|------|------------------|
| UI / body | `Inter` → `DM Sans` → `Roboto` → `system-ui` |
| Mono | `Cascadia Code` → `JetBrains Mono` → `Consolas` |

Display / marketing may still use a **serif** (e.g. Fraunces) for headlines.

## Where to pull from

| Surface | Source |
|---------|--------|
| CSS / web | `--pc-font-ui` / `--pc-font-mono` in `design/powercore-chrome.tokens.css` |
| Tk / Vault tray | `tray.powercore_chrome.ui_font()` / `mono_font()` |
| Hub WinForms | Resolve same UI stack (see `tools/powercore-hub.ps1`) |
| Store / web | Load Inter (or DM Sans) from Google Fonts; CSS stack starts with `Inter` |

Do not hardcode competing stacks (Segoe-first, IBM Plex-first) for product UI.
