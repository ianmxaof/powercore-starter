# PowerCore Chrome — dropdowns & menus

**Rule (locked):** Every select / dropdown / context menu in any PowerCore product
must look like the **Hub tray context menu** (dark elevated surface, chrome border,
indigo hover, cyan active text, sharp corners). Never ship the OS-native white
Combobox / `<select>` popdown.

## Reference

| Surface | Implementation |
|---|---|
| Hub system tray | `tools/powercore-chrome-menu.ps1` → `PowerCoreMenuRendererV4` |
| Vault / Tk shells | `tray/powercore_chrome_dropdown.py` → `PowerCoreChromeDropdown` |
| Vault / Tk context menus | `tray/powercore_chrome_menu.py` → `PowerCoreChromeContextMenu` |
| Tokens | `design/powercore-chrome.tokens.css` (`--pc-menu-*`) |
| Shared hex map | `tray/powercore_chrome.py` → `PC` |

## Do

- Use `PowerCoreChromeDropdown` (or a CSS/Vue/Tauri twin styled to `--pc-menu-*`) for all pickers.
- Use `PowerCoreChromeContextMenu` for every right-click / overflow menu — screen-aware entries, checks, radios, nested submenus. Never `tk.Menu` / OS-native context chrome.
- Keep section headers violet (owned) / cyan (catalog) when the menu has sections.
- Match Hub hover: `--pc-menu-hover` (`#1a1f35`) + accent foreground.

## Do not

- `ttk.Combobox` / WinForms default ComboBox / unstyled HTML `<select>` for product UI.
- `tk.Menu` / system ContextMenuStrip defaults / light-white list popovers.
- Light/white list popovers, blue system selection, rounded “Material” menus.

## New product checklist

1. Import tokens (CSS copy or `PC` dict).
2. Wire selects through the Chrome dropdown primitive for that stack.
3. Wire any right-click surface through `PowerCoreChromeContextMenu` (or stack twin).
4. Screenshot against Hub tray menu before ship.
