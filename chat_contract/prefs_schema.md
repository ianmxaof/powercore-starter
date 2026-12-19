# Shared AI chat prefs schema (v1)

**Default path:** `%LOCALAPPDATA%\PowerCore\chat\prefs.json`  
**Override:** `POWERCORE_CHAT_PREFS_FILE` (absolute path)

Resolved via `vault.paths.chat_prefs_path()`.

## Document shape

```json
{
  "version": 1,
  "favorites": {
    "openai_compatible": ["model-id"],
    "openrouter": []
  },
  "recents": {
    "openai_compatible": ["model-id"]
  },
  "sticky": {
    "route_mode": "fixed",
    "provider": "openai_compatible",
    "model_id": "model-id",
    "openai_compatible_base_url": "https://api.featherless.ai/v1"
  },
  "updatedAt": "<iso-8601>"
}
```

## Rules

- **Scopes:** `openrouter`, `openai_compatible`, `gemini`, `anthropic`, `pack:<id>`.
- **Vault map:** rotator `featherless` → scope `openai_compatible` + Featherless base URL on sticky.
- **Corrupt / missing:** treat as empty prefs (`version: 1`).
- **Concurrency:** atomic write (`prefs.json.tmp` → `os.replace`); retry up to 3×.
- **Migration:** if shared has no favorites and no sticky, merge Vault rotator + Notes snapshots once, then prefer shared.
