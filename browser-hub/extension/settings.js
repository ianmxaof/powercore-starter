// Shared settings storage — loaded both as a classic script in gallery.html
// (and safe to importScripts() from a service worker), so there's one definition of the
// schema and defaults.

const PC_HUB_SETTINGS_KEY = "pcHubSettings";
const PC_HUB_SETTINGS_DEFAULTS = {
  convertToPngDefault: false,
  downloadFolder: "PowerCore Hub",
  useSaveAsPrompt: false,
  /** Route Vincent chat .md exports into `{downloadFolder}/{domain}/` (Downloads-relative). */
  documentExportSortByDomain: true,
  /** Collected grid tiles per page (12 / 24 / 48 / 64 / 96). */
  collectedPageSize: 24,
  /** Collected sort: addedAt (newest) is the default so page 1 shows fresh captures. */
  collectedSort: "addedAt",
  /**
   * Vincent page-focus cycle: current | all | none.
   * Controls whether Ask attaches the active tab, every injectable tab in the
   * window, or no browser-tab context.
   */
  tabFocusMode: "current",
  /**
   * Vincent ⚙ panel sashes (px). Null = auto layout until the user drags.
   * Prefs = Chat preferences block height; instr = custom-instructions block.
   */
  settingsPrefsHeight: null,
  settingsInstrHeight: null,
  /**
   * Org slug for Vault secret auto-names (powercore-example-api).
   * Editable in Settings; used when pattern hints miss.
   */
  organizationName: "powercore",
};

async function pcHubGetSettings() {
  const data = await chrome.storage.local.get(PC_HUB_SETTINGS_KEY);
  return { ...PC_HUB_SETTINGS_DEFAULTS, ...(data[PC_HUB_SETTINGS_KEY] || {}) };
}

// Same read-modify-write race 3a fixed for pcHubCollected applies here: two
// settings changed close together (e.g. toggling PNG conversion while also
// editing the download folder) could otherwise read the same snapshot and
// the second write would silently undo the first's change. Serialized per
// script context (background vs. the panel each get their own queue, which
// is fine — they write disjoint keys in the common case, and chrome.storage
// itself serializes the actual disk writes).
let pcHubSettingsQueue = Promise.resolve();

function pcHubSetSetting(key, value) {
  const run = pcHubSettingsQueue.then(async () => {
    const current = await pcHubGetSettings();
    current[key] = value;
    await chrome.storage.local.set({ [PC_HUB_SETTINGS_KEY]: current });
    return current;
  });
  // A failed write rejects only its own caller; the queue stays usable for the next setting.
  pcHubSettingsQueue = run.catch(() => {});
  return run;
}
