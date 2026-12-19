// PowerCore Browser Hub service worker. The side panel (gallery.html) does the work; the worker
// only makes the toolbar icon open it.

// Set on every service-worker wake (not just onInstalled) so it survives
// browser restarts — onInstalled alone only fires on install/update.
chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true }).catch(() => {});
