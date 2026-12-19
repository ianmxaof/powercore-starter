# PowerCore Browser Hub

A free Chrome / Edge side panel from [PowerCore](https://powercore.app):

- **Gallery**: scan the current tab for images and videos, pick what you want, and save it.
- **Collected**: keep picks across pages, filter by site, and download them as a ZIP.
- **Vincent**: chat in the side panel using the keys in your local PowerCore Vault. Ask about the
  page you are on, attach a screenshot or a PDF, and get answers in plain markdown.

The Hub talks only to the Vault on your own PC (`127.0.0.1:18792`). It never stores your API keys;
the Vault keeps them.

## Install (unpacked)

1. Start the Vault first (see the main [README](../README.md)).
2. Open `chrome://extensions` (or `edge://extensions`) and turn on **Developer mode**.
3. Click **Load unpacked** and pick the `browser-hub/extension` folder.
4. Click the PowerCore icon in the toolbar to open the side panel.
5. On the **Hub** tab, click **Connect to Vault**, then click **Allow** in the Vault window.

## Third-party code

`extension/vendor/` holds Mermaid, pdf.js and Tesseract.js so diagrams, PDF text and screenshot
text recognition work offline. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). To refresh
them, run the matching `scripts/fetch-*.ps1`.

## Pack a ZIP

```powershell
.\scripts\pack.ps1
```

Writes `dist/powercore-browser-hub-<version>.zip` from `extension/` only. The script refuses to
pack if it finds anything shaped like an API key or private key.

## Tests

```powershell
npm install
npm test
```

Tests run the side panel in jsdom with a stubbed `chrome` API and a fake Vault, so they need no
browser and no running Vault.
