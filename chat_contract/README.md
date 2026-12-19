# PowerCore chat contract

Shared system-prompt assets and chat UX helpers used by Vincent.

## Layout

- `prompt_core.md` — portable voice and anti-spam rules (no product names or tools).
- `overlays/quick_ask.md` — Vincent's product overlay for the Vault tray.
- `ui_defaults.md` — history rail, send keys, per-reply actions, markdown subset expectations.
- `history_schema.md` / `history.py` — on-disk chat history JSON shape, load/save, fork cap.
- `history_ui.py` — recency buckets and chat summaries for the history rail.
- `prefs_schema.md` / `prefs.py` — favorites + sticky model (`prefs.json`).
- `actions.py` — copy/fork/redo helpers.
- `markdown_subset.py` — markdown parser for the Tk chat view.
- `thinking.py` — split `<think>` / reasoning fences from the visible answer.
- `reply_sanitize.py` — role-label strip + empty-answer recovery.
- `compose.py` — layer core + overlay + user instructions into one system prompt.

## Python API

```python
from chat_contract.compose import compose_system_prompt, load_overlay, load_prompt_core
from chat_contract import history
from chat_contract.prefs import load_prefs, save_prefs
from chat_contract.actions import clone_messages_through_index, redo_truncate
from chat_contract.markdown_subset import parse_markdown_subset
```

Keep this package free of app-specific imports.
