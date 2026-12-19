# Shared chat history schema (v1)

**Default path:** `%LOCALAPPDATA%\PowerCore\chat\history.json`  
**Override:** `POWERCORE_CHAT_HISTORY_FILE` (absolute path)

Resolved via `vault.paths.chat_history_path()`.

## Document shape

```json
{
  "version": 1,
  "activeChatId": "<uuid>|null",
  "chats": [
    {
      "id": "<uuid>",
      "title": "…",
      "messages": [{ "role": "user|assistant", "content": "…" }],
      "createdAt": "<iso-8601>",
      "updatedAt": "<iso-8601>",
      "lastProvider": "…?",
      "lastModel": "…?",
      "source": "notes|vault|?",
      "archived": "true?"
    }
  ]
}
```

## Rules

- **Title:** first user message line, trimmed; slash commands → `Verb: rest`; chatty openers stripped when substance remains; truncate to 48 chars (`45` + `…`) when longer.
- **Fork title:** `Fork · {short parent title}`; do not double-prefix if already fork-prefixed.
- **Archive:** optional `archived: true` soft-hides the chat from Day/Yesterday/… buckets; Vault shows it under **Archived**. Omit the key (or delete it) when unarchived.
- **Soft cap:** 100 chats by default; drop oldest by `updatedAt` when over cap (`enforce_cap`). Archived chats still count toward the cap.
- **Messages:** unknown keys on message dicts (e.g. `thinking`, `variants`, `at`) are preserved on load/save. Prefer `at` (ISO-8601) on assistant turns for Copy-row timestamps.
- **Search:** `search_chats(state, q)` ranks by title + message text overlap (local; not embeddings).
- **Export:** `format_chat_markdown` writes title + every turn; assistant turns with `thinking`
  emit `### Thinking` then `### Answer` so Save As matches what Hub/Vault showed in the UI.
- **Concurrency:** atomic write (`history.json.tmp` → `os.replace`); retry up to 3× on lock/contention.
- **Corrupt / missing file:** treat as empty state (`version: 1`, no chats).

## Migration (Notes)

On first read in Notes: if shared file is missing and Electron `assistant-chats.json` exists, copy into shared path once, then prefer shared storage.
