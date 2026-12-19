# PowerCore Starter

A free, local-first toolkit for Windows from [PowerCore](https://powercore.app):

- **Vault**: a tray app that stores your API keys and credentials in Windows Credential Manager,
  with a small local service on `127.0.0.1` so your own tools can use them.
- **Vincent**: a chat assistant inside the Vault that uses *your* keys. Add one LLM key and start
  chatting. Add several and Vincent can switch between them automatically when one fails or runs
  out of quota.
- **Products tab**: browse other PowerCore tools and open their product pages.
- **Browser Hub**: a Chrome / Edge side panel for saving page images and videos, with Vincent chat
  that uses the keys in your Vault. See [`browser-hub/README.md`](browser-hub/README.md).

Everything runs on your PC. The Vault service only answers requests from this machine.

Keys are never written to disk as plain text. They live in Windows Credential Manager; a value
too large for Credential Manager is encrypted to your Windows account (DPAPI) before it is saved.

## Requirements

- Windows 10 or 11
- Python 3.13 (`py -3.13` from [python.org](https://www.python.org/downloads/))

## Install and run

```powershell
# Download the zip (or clone this repo), then from the folder:
.\Start.ps1
```

The first run creates a `.venv` folder and installs the requirements. After that, `Start.ps1`
starts the Vault service (if it isn't running) and opens the tray app.

## First run

1. Open the **Secrets** tab and click **Capture clipboard** (or paste a key). The Vault suggests a
   name such as `OPENROUTER_API_KEY` and saves the value to Credential Manager.
2. Open the **Vincent** tab, pick a provider, and send a message.
3. Add more keys whenever you like. With two or more, choose **Auto** in Vincent to let it fail
   over between them.

### Use a subscription you already have

If you have the Claude Code, Codex, Gemini or OpenCode command-line tools installed and signed in,
Vincent can route chats through them instead of an API key. Install the CLI, sign in once in a
terminal, then pick it in Vincent's provider list.

### Web search in Vincent

Save a `FIRECRAWL_API_KEY` (or `PERPLEXITY_API_KEY`) in the Vault to turn on web search.

## Settings

Optional environment variables are listed in [`.env.example`](.env.example) (data folder, port,
Credential Manager prefix).

## Updates

At most once a day, Vault reads [`vault-latest.json`](https://powercore.app/data/vault-latest.json)
from powercore.app (no account, no data sent) and shows a small popup when a newer version is out.
Clicking it opens the download page; nothing is installed automatically. Turn it off with
`POWERCORE_UPDATE_CHECK=0`. **Settings → Updates** checks on demand.

Notices like this go to the Windows notification center (as "PowerCore Vault"), and Browser Hub
tips go there through Chrome. If Windows notifications are off or unavailable, they show as a small
popup instead; `POWERCORE_TOAST_NATIVE=0` always uses the popup.

## Tests

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

Tests use a temporary data folder, a separate port and a throwaway Credential Manager prefix, so
they never touch an existing Vault.

## License

The code is under the [MIT License](LICENSE). Third-party libraries bundled with the Browser Hub
keep their own licenses; see [`browser-hub/THIRD_PARTY_NOTICES.md`](browser-hub/THIRD_PARTY_NOTICES.md).

## Branding

The PowerCore name, the images in `design/brand/` and the Browser Hub icons in
`browser-hub/extension/icons/` are PowerCore branding and are not covered by the MIT License. See
[`design/brand/README.md`](design/brand/README.md).
