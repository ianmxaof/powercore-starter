// PowerCore Browser Hub service worker. The side panel (gallery.html) does the work; the worker
// only makes the toolbar icon open it.

// Set on every service-worker wake (not just onInstalled) so it survives
// browser restarts — onInstalled alone only fires on install/update.
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});

// Notification clicks land here so the link still opens after the side panel closes.
// upsell-toast.js stores each notification's (already https://powercore.app-only) link in session storage.
if (chrome.notifications && chrome.notifications.onClicked) {
  chrome.notifications.onClicked.addListener(async (id) => {
    if (!String(id).startsWith("pc-upsell:")) return;
    try {
      const got = await chrome.storage.session.get(id);
      const url = got && got[id];
      if (url) await chrome.tabs.create({ url });
      await chrome.storage.session.remove(id);
    } catch (_) {
      /* storage cleared or tab blocked: nothing to open */
    }
    chrome.notifications.clear(id);
  });
}
