// Injected on demand via chrome.scripting.executeScript (every frame), right
// after media-scan-lib.js — not a persistent content script.
// Generic scan: no site-specific logic, no adult-site handling. Per-host URL
// rules are the user's own (Tools → Full-size URL rules).
async function pcHubScanPageMedia() {
  let rules = [];
  try {
    const data = await chrome.storage.local.get("pcHubUrlRules");
    if (Array.isArray(data.pcHubUrlRules)) rules = data.pcHubUrlRules;
  } catch (_) {}
  if (!window.pcHubMediaScan) return { pageUrl: location.href, pageTitle: document.title, items: [], suggestions: [] };
  return window.pcHubMediaScan.scanDocument(document, { rules });
}
