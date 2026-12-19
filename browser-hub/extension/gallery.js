const STORAGE_KEY_COLLECTED = "pcHubCollected";

const navButtons = Array.from(document.querySelectorAll(".pc-nav-tab"));
const panels = {
  ask: document.getElementById("view-ask"),
  gallery: document.getElementById("view-gallery"),
  collected: document.getElementById("view-collected"),
  tools: document.getElementById("view-tools"),
  hub: document.getElementById("view-hub"),
};

function setActivePanel(name) {
  // Leaving Gallery/Collected (or switching between them) closes the browse overlay.
  if (typeof pcHubBrowseIsOpen === "function" && pcHubBrowseIsOpen() && name !== pcHubBrowseState.view) {
    pcHubBrowseClose();
  }
  navButtons.forEach((btn) => btn.setAttribute("aria-selected", String(btn.dataset.panel === name)));
  Object.entries(panels).forEach(([key, el]) => el.classList.toggle("active", key === name));
  if (name === "collected") renderCollected();
  // Ask owns the composer now; Hub still owns the Vault strip (module-registry
  // context) and its own Refresh button. Both read the same refreshVaultStatus()
  // output since the strip/composer DOM nodes exist regardless of which tab is
  // currently shown — opening either tab re-checks Vault.
  if (name === "hub" || name === "ask") refreshVaultStatus();
  if (name === "ask" && typeof pcHubRefreshBrowserTabsUi === "function") {
    pcHubRefreshBrowserTabsUi();
  }
}

navButtons.forEach((btn) => {
  btn.addEventListener("click", () => setActivePanel(btn.dataset.panel));
});

/** Popout workstation: gallery.html?vincent=1 — Vincent-only window. */
(function pcHubBootVincentWorkstation() {
  try {
    const q = new URLSearchParams(location.search || "");
    if (q.get("vincent") !== "1") return;
    document.body.classList.add("pc-vincent-workstation");
    document.title = "Vincent · PowerCore";
    setActivePanel("ask");
    const pop = document.getElementById("qaPopoutBtn");
    if (pop) {
      pop.hidden = true;
      pop.title = "Already popped out";
    }
  } catch (_) {
    /* ignore */
  }
})();

async function getCollected() {
  const data = await chrome.storage.local.get(STORAGE_KEY_COLLECTED);
  return Array.isArray(data[STORAGE_KEY_COLLECTED]) ? data[STORAGE_KEY_COLLECTED] : [];
}

// Serialize all read-modify-write access to storage so two quick clicks
// (Collect, Collect, Remove, ...) can't race and silently drop an item.
let collectedQueue = Promise.resolve();

// The queue itself must survive a failed write (e.g. storage quota): each caller still sees its own
// rejection, but the next click starts from a settled queue instead of inheriting the failure.
function enqueueCollected(task) {
  const run = collectedQueue.then(task);
  collectedQueue = run.catch(() => {});
  return run;
}

function pcHubDedupeKey(src) {
  const S = typeof pcHubMediaScan !== "undefined" ? pcHubMediaScan : null;
  if (S && typeof S.dedupeKey === "function") return S.dedupeKey(src) || String(src || "");
  return String(src || "");
}

function pcHubItemCategory(item) {
  const S = typeof pcHubMediaScan !== "undefined" ? pcHubMediaScan : null;
  if (S && typeof S.itemCategory === "function") return S.itemCategory(item);
  return String((item && item.type) || "other").toLowerCase() || "other";
}

function pcHubStampCollectedItem(item) {
  const row = item && typeof item === "object" ? { ...item } : { src: String(item || "") };
  const ts = Number(row.addedAt);
  row.addedAt = Number.isFinite(ts) && ts > 0 ? ts : Date.now();
  return row;
}

function addCollected(item) {
  return enqueueCollected(async () => {
    const items = await getCollected();
    const stamped = pcHubStampCollectedItem(item);
    const key = pcHubDedupeKey(stamped.src);
    if (items.some((i) => pcHubDedupeKey(i.src) === key)) return items;
    items.push(stamped);
    await chrome.storage.local.set({ [STORAGE_KEY_COLLECTED]: items });
    return items;
  });
}

function removeCollected(src) {
  return removeCollectedMany([src]);
}

// Bulk variants: one storage read + one write for any number of items.
// Resolves to { added, already } so the caller can say what actually changed.
function addCollectedMany(newItems) {
  return enqueueCollected(async () => {
    const items = await getCollected();
    const have = new Set(items.map((i) => pcHubDedupeKey(i.src)));
    let added = 0;
    // Stagger timestamps so a multi-select Collect still sorts newest-last-picked first.
    const base = Date.now();
    for (let i = 0; i < newItems.length; i++) {
      const stamped = pcHubStampCollectedItem({
        ...newItems[i],
        addedAt: Number(newItems[i] && newItems[i].addedAt) || base + i,
      });
      const key = pcHubDedupeKey(stamped.src);
      if (!key || have.has(key)) continue;
      have.add(key);
      items.push(stamped);
      added += 1;
    }
    if (added) await chrome.storage.local.set({ [STORAGE_KEY_COLLECTED]: items });
    return { added, already: newItems.length - added };
  });
}

function removeCollectedMany(srcs) {
  const drop = new Set(srcs);
  const dropKeys = new Set(srcs.map((s) => pcHubDedupeKey(s)));
  return enqueueCollected(async () => {
    const items = (await getCollected()).filter(
      (i) => !drop.has(i.src) && !dropKeys.has(pcHubDedupeKey(i.src)),
    );
    await chrome.storage.local.set({ [STORAGE_KEY_COLLECTED]: items });
    return items;
  });
}

// ---------------------------------------------------------------- Tile selection
// Gallery and Collected each keep their own selection, keyed by item src.
// Click = toggle, Shift+click = range from the last clicked tile, Ctrl/Cmd+click = toggle,
// right-click = context menu over the selection.
const pcHubSelection = {
  gallery: { keys: new Set(), anchor: -1, gridId: "galleryGrid" },
  collected: { keys: new Set(), anchor: -1, gridId: "collectedGrid" },
};
const pcHubViewPrefs = {
  gallery: { filter: "", sort: "default" },
  collected: { filter: "", sort: "addedAt", source: "", page: 0, pageSize: 24 },
};

const PC_HUB_COLLECTED_SORTS = [
  "addedAt",
  "addedAtAsc",
  "default",
  "source",
  "type",
  "nameAsc",
  "nameDesc",
  "resDesc",
  "resAsc",
];

function pcHubNormalizeCollectedSort(raw) {
  const s = String(raw || "").trim();
  return PC_HUB_COLLECTED_SORTS.includes(s) ? s : "addedAt";
}
let pcHubCollectedItems = [];
const PC_HUB_COLLECTED_PAGE_SIZES = [12, 24, 48, 64, 96];
// Mutable override for smoke tests that need a size outside the select options.
var PC_HUB_COLLECTED_PAGE_SIZE = 0;

function pcHubNormalizeCollectedPageSize(raw) {
  const n = Number(raw);
  if (!Number.isFinite(n) || n <= 0) return 24;
  const floor = Math.floor(n);
  if (PC_HUB_COLLECTED_PAGE_SIZES.includes(floor)) return floor;
  // Tests may force an odd size via PC_HUB_COLLECTED_PAGE_SIZE.
  if (Number(PC_HUB_COLLECTED_PAGE_SIZE) === floor) return floor;
  return 24;
}

function pcHubCollectedPageSize() {
  if (Number(PC_HUB_COLLECTED_PAGE_SIZE) > 0) {
    return pcHubNormalizeCollectedPageSize(PC_HUB_COLLECTED_PAGE_SIZE);
  }
  return pcHubNormalizeCollectedPageSize(pcHubViewPrefs.collected.pageSize);
}

function pcHubSyncCollectedPageSizeSelect() {
  const sel = document.getElementById("collectedPageSize");
  if (!sel) return;
  const size = String(pcHubCollectedPageSize());
  if (Array.from(sel.options).some((o) => o.value === size)) sel.value = size;
  else sel.value = "24";
}

function pcHubSyncCollectedSortSelect() {
  const sel = document.getElementById("collectedSort");
  if (!sel) return;
  const sort = pcHubNormalizeCollectedSort(pcHubViewPrefs.collected.sort);
  pcHubViewPrefs.collected.sort = sort;
  if (Array.from(sel.options).some((o) => o.value === sort)) sel.value = sort;
  else sel.value = "addedAt";
}

function pcHubRawItems(view) {
  return view === "gallery" ? pcHubScanState.items : pcHubCollectedItems;
}

function pcHubItemSortName(item) {
  try {
    const path = new URL(item.src).pathname;
    const base = path.split("/").filter(Boolean).pop() || path;
    return decodeURIComponent(base).toLowerCase();
  } catch (_) {
    return String(item.src || "").toLowerCase();
  }
}

/** Site the item was collected from (page URL preferred; media CDN is only a fallback). */
function pcHubItemSite(item) {
  const candidates = [item && item.pageUrl, item && item.src];
  for (const raw of candidates) {
    if (!raw) continue;
    try {
      let host = new URL(raw).hostname.toLowerCase();
      if (host.startsWith("www.")) host = host.slice(4);
      if (host) return host;
    } catch (_) {
      /* try next */
    }
  }
  return "";
}

function pcHubItemPixels(item) {
  const w = Number(item.width) || 0;
  const h = Number(item.height) || 0;
  return w * h;
}

/** Epoch ms when the item was collected; legacy rows without addedAt use storage index. */
function pcHubItemAddedAt(item, indexInRaw) {
  const n = Number(item && item.addedAt);
  if (Number.isFinite(n) && n > 0) return n;
  return typeof indexInRaw === "number" ? indexInRaw : 0;
}

/**
 * Backfill addedAt on legacy Collected rows (older → lower ts) so Date-added sort
 * still puts last-appended capture-order items on page 1 when sorted newest-first.
 */
function pcHubBackfillCollectedAddedAt(items) {
  if (!Array.isArray(items) || !items.length) return { items, dirty: false };
  let dirty = false;
  const base = Date.now() - items.length;
  const out = items.map((it, i) => {
    const n = Number(it && it.addedAt);
    if (Number.isFinite(n) && n > 0) return it;
    dirty = true;
    return { ...it, addedAt: base + i };
  });
  return { items: out, dirty };
}

function pcHubSortItems(list, sort, rawIndexBySrc) {
  if (!sort || sort === "default") return list.slice();
  const TYPE_ORDER = { image: 0, video: 1, article: 2, other: 3 };
  const out = list.slice();
  const idx = (item) => {
    if (!rawIndexBySrc) return 0;
    const hit = rawIndexBySrc.get(item && item.src);
    return typeof hit === "number" ? hit : 0;
  };
  out.sort((a, b) => {
    if (sort === "addedAt") {
      return (
        pcHubItemAddedAt(b, idx(b)) - pcHubItemAddedAt(a, idx(a)) ||
        pcHubItemSortName(a).localeCompare(pcHubItemSortName(b))
      );
    }
    if (sort === "addedAtAsc") {
      return (
        pcHubItemAddedAt(a, idx(a)) - pcHubItemAddedAt(b, idx(b)) ||
        pcHubItemSortName(a).localeCompare(pcHubItemSortName(b))
      );
    }
    if (sort === "source") {
      const d = pcHubItemSite(a).localeCompare(pcHubItemSite(b));
      return d || pcHubItemSortName(a).localeCompare(pcHubItemSortName(b));
    }
    if (sort === "type") {
      const d = (TYPE_ORDER[pcHubItemCategory(a)] ?? 9) - (TYPE_ORDER[pcHubItemCategory(b)] ?? 9);
      return d || pcHubItemSortName(a).localeCompare(pcHubItemSortName(b));
    }
    if (sort === "nameAsc") return pcHubItemSortName(a).localeCompare(pcHubItemSortName(b));
    if (sort === "nameDesc") return pcHubItemSortName(b).localeCompare(pcHubItemSortName(a));
    if (sort === "resDesc") return pcHubItemPixels(b) - pcHubItemPixels(a) || pcHubItemSortName(a).localeCompare(pcHubItemSortName(b));
    if (sort === "resAsc") return pcHubItemPixels(a) - pcHubItemPixels(b) || pcHubItemSortName(a).localeCompare(pcHubItemSortName(b));
    return 0;
  });
  return out;
}

/** Filtered + sorted list (selection / Collect all / Zip all / browse use this — not just the current page). */
function pcHubViewItems(view) {
  const prefs = pcHubViewPrefs[view];
  let list = pcHubRawItems(view);
  if (prefs.filter) list = list.filter((i) => pcHubItemCategory(i) === prefs.filter);
  if (view === "collected" && prefs.source) {
    list = list.filter((i) => pcHubItemSite(i) === prefs.source);
  }
  let rawIndexBySrc = null;
  if (view === "collected" && (prefs.sort === "addedAt" || prefs.sort === "addedAtAsc")) {
    rawIndexBySrc = new Map(pcHubCollectedItems.map((it, i) => [it.src, i]));
  }
  return pcHubSortItems(list, prefs.sort, rawIndexBySrc);
}

/** Current page slice for the Collected grid only. */
function pcHubCollectedPageItems() {
  const list = pcHubViewItems("collected");
  const size = pcHubCollectedPageSize();
  const totalPages = Math.max(1, Math.ceil(list.length / size) || 1);
  const prefs = pcHubViewPrefs.collected;
  prefs.page = Math.min(Math.max(0, prefs.page || 0), totalPages - 1);
  const start = prefs.page * size;
  return { list, pageItems: list.slice(start, start + size), start, totalPages, size };
}

function pcHubFillCollectedSources(items) {
  const sel = document.getElementById("collectedSource");
  if (!sel) return;
  const hosts = Array.from(
    new Set(items.map((i) => pcHubItemSite(i)).filter(Boolean)),
  ).sort((a, b) => a.localeCompare(b));
  const prev = pcHubViewPrefs.collected.source || sel.value || "";
  const keep = prev && hosts.includes(prev) ? prev : "";
  sel.innerHTML =
    `<option value="">All sites</option>` +
    hosts.map((h) => `<option value="${h}">${h}</option>`).join("");
  sel.value = keep;
  pcHubViewPrefs.collected.source = keep;
}

function pcHubSelectedItems(view) {
  const { keys } = pcHubSelection[view];
  return pcHubViewItems(view).filter((i) => keys.has(i.src));
}

// Drop keys for items no longer shown (rescan, remove, filter change, storage change elsewhere).
function pcHubPruneSelection(view) {
  const sel = pcHubSelection[view];
  const live = new Set(pcHubViewItems(view).map((i) => i.src));
  for (const k of sel.keys) if (!live.has(k)) sel.keys.delete(k);
  if (sel.anchor >= live.size) sel.anchor = -1;
}

function pcHubSyncSelectionUi(view) {
  const sel = pcHubSelection[view];
  const items = pcHubViewItems(view);
  const grid = document.getElementById(sel.gridId);
  grid.querySelectorAll(".pc-tile").forEach((tile) => {
    const on = sel.keys.has(tile.dataset.src);
    tile.classList.toggle("is-selected", on);
    tile.setAttribute("aria-selected", String(on));
  });
  // Count only keys that are still on a visible tile (filter may have dropped others already).
  const visibleKeys = items.filter((i) => sel.keys.has(i.src));
  const n = visibleKeys.length;
  const all = items.length > 0 && n === items.length;
  const prefix = view === "gallery" ? "gallery" : "collected";
  document.getElementById(`${prefix}SelCount`).textContent = n ? `${n} selected` : "";
  const selectAllBtn = document.getElementById(view === "gallery" ? "btnGallerySelectAll" : "btnCollectedSelectAll");
  selectAllBtn.disabled = !items.length;
  selectAllBtn.textContent = all ? "Deselect all" : "Select all";
  if (view === "gallery") {
    document.getElementById("btnCollectSelected").disabled = !n;
    document.getElementById("btnCollectSelected").textContent = n ? `Collect selected (${n})` : "Collect selected";
    document.getElementById("btnCollectAll").disabled = !items.length;
  } else {
    document.getElementById("btnZipSelected").disabled = !n;
    document.getElementById("btnZipSelected").textContent = n ? `Zip selected (${n})` : "Zip selected";
    document.getElementById("btnRemoveSelected").disabled = !n;
    document.getElementById("btnDownloadAll").disabled = !pcHubRawItems("collected").length;
  }
}

function pcHubSetSelection(view, srcs) {
  const sel = pcHubSelection[view];
  sel.keys = new Set(srcs);
  pcHubSyncSelectionUi(view);
}

function pcHubSelectAll(view) {
  pcHubSetSelection(view, pcHubViewItems(view).map((i) => i.src));
}

function pcHubDeselectAll(view) {
  pcHubSetSelection(view, []);
}

function pcHubToggleSelectAll(view) {
  const items = pcHubViewItems(view);
  const n = items.filter((i) => pcHubSelection[view].keys.has(i.src)).length;
  const all = items.length > 0 && n === items.length;
  if (all) pcHubDeselectAll(view);
  else pcHubSelectAll(view);
}

function pcHubApplyViewPrefs(view) {
  const filterEl = document.getElementById(view === "gallery" ? "galleryFilter" : "collectedFilter");
  const sortEl = document.getElementById(view === "gallery" ? "gallerySort" : "collectedSort");
  const sourceEl = view === "collected" ? document.getElementById("collectedSource") : null;
  const prevFilter = pcHubViewPrefs[view].filter;
  const prevSort = pcHubViewPrefs[view].sort;
  const prevSource = view === "collected" ? pcHubViewPrefs.collected.source : "";
  if (filterEl) pcHubViewPrefs[view].filter = filterEl.value || "";
  if (sortEl) {
    pcHubViewPrefs[view].sort =
      view === "collected"
        ? pcHubNormalizeCollectedSort(sortEl.value)
        : sortEl.value || "default";
  }
  if (sourceEl) pcHubViewPrefs.collected.source = sourceEl.value || "";
  // Filter / source / sort changes jump back to page 1 so the grid isn't empty on a stale page.
  if (
    view === "collected" &&
    (pcHubViewPrefs.collected.filter !== prevFilter ||
      pcHubViewPrefs.collected.sort !== prevSort ||
      pcHubViewPrefs.collected.source !== prevSource)
  ) {
    pcHubViewPrefs.collected.page = 0;
  }
  if (
    view === "collected" &&
    pcHubViewPrefs.collected.sort !== prevSort &&
    typeof pcHubSetSetting === "function"
  ) {
    pcHubSetSetting("collectedSort", pcHubViewPrefs.collected.sort).catch(() => {});
  }
  if (view === "gallery") renderScanResults();
  else renderCollected();
}

function pcHubCollectedSetPage(delta) {
  pcHubViewPrefs.collected.page = (pcHubViewPrefs.collected.page || 0) + delta;
  renderCollected();
}

let pcHubCollectedPageSizeLoaded = false;

async function pcHubEnsureCollectedPageSize() {
  if (pcHubCollectedPageSizeLoaded) return;
  pcHubCollectedPageSizeLoaded = true;
  try {
    if (typeof pcHubGetSettings === "function") {
      const settings = await pcHubGetSettings();
      pcHubViewPrefs.collected.pageSize = pcHubNormalizeCollectedPageSize(settings.collectedPageSize);
      pcHubViewPrefs.collected.sort = pcHubNormalizeCollectedSort(settings.collectedSort);
    }
  } catch (_) {
    /* keep default */
  }
  pcHubSyncCollectedPageSizeSelect();
  pcHubSyncCollectedSortSelect();
}

function pcHubCollectedApplyPageSize(raw, { persist = true } = {}) {
  const size = pcHubNormalizeCollectedPageSize(raw);
  const prev = Number(pcHubViewPrefs.collected.pageSize) || 24;
  pcHubViewPrefs.collected.pageSize = size;
  PC_HUB_COLLECTED_PAGE_SIZE = 0; // user pick wins over any test override
  pcHubCollectedPageSizeLoaded = true;
  if (size !== prev) pcHubViewPrefs.collected.page = 0;
  pcHubSyncCollectedPageSizeSelect();
  if (persist && typeof pcHubSetSetting === "function") {
    pcHubSetSetting("collectedPageSize", size).catch(() => {});
  }
  renderCollected();
}

function pcHubOnTileClick(view, index, e) {
  const sel = pcHubSelection[view];
  const items = pcHubViewItems(view);
  const item = items[index];
  if (!item) return;
  if (e.shiftKey && sel.anchor >= 0) {
    const a = Math.min(sel.anchor, index);
    const b = Math.max(sel.anchor, index);
    sel.keys = new Set(items.slice(a, b + 1).map((i) => i.src));
  } else {
    if (sel.keys.has(item.src)) sel.keys.delete(item.src);
    else sel.keys.add(item.src);
    sel.anchor = index;
  }
  pcHubSyncSelectionUi(view);
}

function pcHubActiveView() {
  if (panels.gallery.classList.contains("active")) return "gallery";
  if (panels.collected.classList.contains("active")) return "collected";
  return null;
}

async function collectItems(items) {
  const statusEl = document.getElementById("galleryStatus");
  if (!items.length) return;
  try {
    const { added, already } = await addCollectedMany(items);
    statusEl.textContent = `Collected ${added}` + (already ? ` (${already} already in Collected)` : "") + ".";
    // Reflect it on the per-tile pills too.
    const collectedSrcs = new Set(items.map((i) => i.src));
    document.querySelectorAll("#galleryGrid .pc-tile").forEach((tile) => {
      const pill = tile.querySelector(".pc-tile__collect");
      if (pill && collectedSrcs.has(tile.dataset.src)) {
        pill.textContent = "Added";
        pill.disabled = true;
      }
    });
  } catch (e) {
    statusEl.textContent = `Collect failed: ${(e && e.message) || e}`;
  }
}

async function downloadItems(items) {
  for (let i = 0; i < items.length; i++) {
    try {
      await downloadSingleItem(items[i], i);
    } catch (_) {
      /* keep going; Chrome's download shelf shows per-file failures */
    }
  }
}

async function removeSelectedCollected() {
  const srcs = Array.from(pcHubSelection.collected.keys);
  if (!srcs.length) return;
  try {
    await removeCollectedMany(srcs);
  } catch (_) {
    /* re-render below shows what is actually stored */
  }
  pcHubSelection.collected.keys.clear();
  pcHubSelection.collected.anchor = -1;
  await renderCollected();
}

// ---------------------------------------------------------------- Tile context menu
const pcTileMenu = document.getElementById("pcTileMenu");

function pcHubMenuEntries(view, clickedItem) {
  const items = pcHubViewItems(view);
  const total = items.length;
  const n = items.filter((i) => pcHubSelection[view].keys.has(i.src)).length;
  const all = total > 0 && n === total;
  const sel = () => pcHubSelectedItems(view);
  const entries =
    view === "gallery"
      ? [
          { label: `Collect selected (${n})`, disabled: !n, run: () => collectItems(sel()) },
          { label: `Collect all (${total})`, disabled: !total, run: () => collectItems(pcHubViewItems("gallery")) },
          { label: `Download selected (${n})`, disabled: !n, run: () => downloadItems(sel()) },
        ]
      : [
          { label: `Zip selected (${n})`, disabled: !n, run: () => zipItems(sel()) },
          { label: `Zip all (${total})`, disabled: !total, run: () => zipItems(pcHubViewItems("collected")) },
          { label: `Download selected (${n})`, disabled: !n, run: () => downloadItems(sel()) },
          { sep: true },
          { label: `Remove selected (${n})`, disabled: !n, danger: true, run: removeSelectedCollected },
        ];
  // Select / Deselect stay as their own rows; filter & sort live only in the toolbar.
  entries.push(
    { sep: true },
    { label: "Select all", disabled: !total || all, run: () => pcHubSelectAll(view) },
    { label: "Deselect all", disabled: !n, run: () => pcHubDeselectAll(view) },
  );
  if (clickedItem) {
    entries.push({ label: "Open in new tab", run: () => chrome.tabs.create && chrome.tabs.create({ url: clickedItem.src }) });
  }
  return entries;
}

function closeTileMenu() {
  if (pcTileMenu.hidden) return;
  pcTileMenu.hidden = true;
  pcTileMenu.innerHTML = "";
}

function openTileMenu(view, clientX, clientY, clickedItem) {
  pcTileMenu.innerHTML = "";
  for (const entry of pcHubMenuEntries(view, clickedItem)) {
    if (entry.sep) {
      const hr = document.createElement("div");
      hr.className = "pc-ctx-menu__sep";
      hr.setAttribute("role", "separator");
      pcTileMenu.appendChild(hr);
      continue;
    }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pc-ctx-menu__item" + (entry.danger ? " pc-ctx-menu__item--danger" : "");
    btn.setAttribute("role", "menuitem");
    btn.textContent = entry.label;
    btn.disabled = !!entry.disabled;
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      closeTileMenu();
      entry.run();
    });
    pcTileMenu.appendChild(btn);
  }
  pcTileMenu.hidden = false;
  // Keep the menu inside the panel (side panels are narrow).
  const rect = pcTileMenu.getBoundingClientRect();
  const left = Math.max(4, Math.min(clientX, window.innerWidth - rect.width - 4));
  const top = Math.max(4, Math.min(clientY, window.innerHeight - rect.height - 4));
  pcTileMenu.style.left = `${left}px`;
  pcTileMenu.style.top = `${top}px`;
  const first = pcTileMenu.querySelector(".pc-ctx-menu__item:not(:disabled)");
  if (first) first.focus();
}

["gallery", "collected"].forEach((view) => {
  document.getElementById(pcHubSelection[view].gridId).addEventListener("contextmenu", (e) => {
    const tile = e.target.closest && e.target.closest(".pc-tile");
    const items = pcHubViewItems(view);
    if (!items.length) return;
    e.preventDefault();
    let clickedItem = null;
    if (tile) {
      clickedItem = items[Number(tile.dataset.index)] || null;
      // Standard file-manager rule: right-clicking outside the selection retargets it.
      if (clickedItem && !pcHubSelection[view].keys.has(clickedItem.src)) {
        pcHubSelection[view].anchor = Number(tile.dataset.index);
        pcHubSetSelection(view, [clickedItem.src]);
      }
    }
    openTileMenu(view, e.clientX, e.clientY, clickedItem);
  });
});

document.addEventListener("click", (e) => {
  if (!pcTileMenu.hidden && !pcTileMenu.contains(e.target)) closeTileMenu();
}, true);
window.addEventListener("blur", closeTileMenu);
document.addEventListener("scroll", closeTileMenu, true);

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (pcHubBrowseIsOpen()) {
      pcHubBrowseClose();
      return;
    }
    if (!pcTileMenu.hidden) {
      closeTileMenu();
      return;
    }
    const view = pcHubActiveView();
    if (view && pcHubSelection[view].keys.size) pcHubSetSelection(view, []);
    return;
  }
  const typing = e.target && (e.target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName || ""));
  if (pcHubBrowseIsOpen() && !typing) {
    if (e.key === "ArrowDown" || e.key === "ArrowRight") {
      e.preventDefault();
      pcHubBrowseStep(1);
      return;
    }
    if (e.key === "ArrowUp" || e.key === "ArrowLeft") {
      e.preventDefault();
      pcHubBrowseStep(-1);
      return;
    }
  }
  if (e.key === "Enter" && !typing && !pcHubBrowseIsOpen() && !e.ctrlKey && !e.metaKey && !e.altKey) {
    const view = pcHubActiveView();
    if (!view) return;
    const items = pcHubViewItems(view);
    const selected = items.filter((i) => pcHubSelection[view].keys.has(i.src));
    if (selected.length !== 1) return;
    e.preventDefault();
    const idx = items.findIndex((i) => i.src === selected[0].src);
    if (idx >= 0) pcHubBrowseOpen(view, idx);
    return;
  }
  if ((e.ctrlKey || e.metaKey) && (e.key === "a" || e.key === "A") && !typing) {
    const view = pcHubActiveView();
    if (!view || !pcHubViewItems(view).length) return;
    e.preventDefault();
    pcHubSetSelection(view, pcHubViewItems(view).map((i) => i.src));
  }
});

// ---------------------------------------------------------------- Full-size browse overlay
const pcBrowseEl = document.getElementById("pcBrowse");
const pcBrowseStage = document.getElementById("pcBrowseStage");
const pcBrowseCounter = document.getElementById("pcBrowseCounter");
const pcBrowseHint = document.getElementById("pcBrowseHint");
const pcBrowseCollectBtn = document.getElementById("pcBrowseCollect");
const pcBrowseDownloadBtn = document.getElementById("pcBrowseDownload");
const pcBrowseOpenTabBtn = document.getElementById("pcBrowseOpenTab");
const pcBrowseCloseBtn = document.getElementById("pcBrowseClose");

const pcHubBrowseState = {
  open: false,
  view: null,
  index: 0,
  wheelAccum: 0,
};

const PC_HUB_BROWSE_WHEEL_THRESH = 60;

function pcHubBrowseIsOpen() {
  return !!(pcBrowseEl && pcHubBrowseState.open && !pcBrowseEl.hidden);
}

function pcHubBrowseHintText(item) {
  if (!item || !item.src) return "";
  try {
    const u = new URL(item.src);
    const base = u.pathname.split("/").filter(Boolean).pop() || u.hostname;
    return `${decodeURIComponent(base)} · ${u.hostname.replace(/^www\./, "")}`;
  } catch (_) {
    return String(item.src).slice(0, 80);
  }
}

function pcHubBrowsePreloadAdjacent(items, index) {
  for (const i of [index - 1, index + 1]) {
    const it = items[i];
    if (!it || !it.src || it.type === "video") continue;
    if (/^(data:|blob:)/i.test(it.src)) continue;
    const img = new Image();
    img.src = it.src;
  }
}

function pcHubBrowseRender() {
  if (!pcHubBrowseIsOpen()) return;
  const view = pcHubBrowseState.view;
  const items = pcHubViewItems(view);
  if (!items.length) {
    pcHubBrowseClose();
    return;
  }
  if (pcHubBrowseState.index < 0) pcHubBrowseState.index = 0;
  if (pcHubBrowseState.index >= items.length) pcHubBrowseState.index = items.length - 1;
  const item = items[pcHubBrowseState.index];
  const n = pcHubBrowseState.index + 1;
  const total = items.length;

  pcBrowseStage.innerHTML = "";
  const usePoster = item.type === "video" && item.stream && item.posterUrl;
  let media;
  if (item.type === "video" && !usePoster) {
    media = document.createElement("video");
    media.src = item.src;
    media.controls = true;
    media.playsInline = true;
    media.setAttribute("playsinline", "");
    if (item.posterUrl) media.poster = item.posterUrl;
  } else {
    media = document.createElement("img");
    media.src = usePoster ? item.posterUrl : item.src;
    media.alt = pcHubBrowseHintText(item);
    if (item.fallbackSrc) {
      media.addEventListener("error", () => {
        if (media.src !== item.fallbackSrc) media.src = item.fallbackSrc;
      }, { once: true });
    }
  }
  media.addEventListener("click", (e) => e.stopPropagation());
  pcBrowseStage.appendChild(media);

  pcBrowseCounter.textContent = `${n} / ${total}`;
  pcBrowseHint.textContent = pcHubBrowseHintText(item);
  pcBrowseCollectBtn.hidden = view !== "gallery";
  pcBrowseCollectBtn.disabled = false;
  pcBrowseCollectBtn.textContent = "Collect";
  pcHubBrowsePreloadAdjacent(items, pcHubBrowseState.index);
}

function pcHubBrowseOpen(view, index) {
  if (!pcBrowseEl || (view !== "gallery" && view !== "collected")) return;
  const items = pcHubViewItems(view);
  if (!items.length || index < 0 || index >= items.length) return;
  closeTileMenu();
  pcHubBrowseState.open = true;
  pcHubBrowseState.view = view;
  pcHubBrowseState.index = index;
  pcHubBrowseState.wheelAccum = 0;
  pcBrowseEl.hidden = false;
  pcHubBrowseRender();
  pcBrowseCloseBtn.focus();
}

function pcHubBrowseClose() {
  if (!pcBrowseEl) return;
  pcHubBrowseState.open = false;
  pcHubBrowseState.view = null;
  pcHubBrowseState.index = 0;
  pcHubBrowseState.wheelAccum = 0;
  pcBrowseStage.innerHTML = "";
  pcBrowseEl.hidden = true;
}

function pcHubBrowseStep(delta) {
  if (!pcHubBrowseIsOpen()) return;
  const items = pcHubViewItems(pcHubBrowseState.view);
  if (!items.length) {
    pcHubBrowseClose();
    return;
  }
  const next = pcHubBrowseState.index + delta;
  if (next < 0 || next >= items.length) return;
  pcHubBrowseState.index = next;
  pcHubBrowseRender();
}

function pcHubBrowseCurrentItem() {
  if (!pcHubBrowseIsOpen()) return null;
  return pcHubViewItems(pcHubBrowseState.view)[pcHubBrowseState.index] || null;
}

if (pcBrowseEl) {
  // Capture phase so <video controls> (common on Collected) cannot eat the gesture.
  pcBrowseEl.addEventListener("wheel", (e) => {
    if (!pcHubBrowseIsOpen()) return;
    e.preventDefault();
    e.stopPropagation();
    pcHubBrowseState.wheelAccum += e.deltaY;
    while (pcHubBrowseState.wheelAccum >= PC_HUB_BROWSE_WHEEL_THRESH) {
      pcHubBrowseState.wheelAccum -= PC_HUB_BROWSE_WHEEL_THRESH;
      pcHubBrowseStep(1);
    }
    while (pcHubBrowseState.wheelAccum <= -PC_HUB_BROWSE_WHEEL_THRESH) {
      pcHubBrowseState.wheelAccum += PC_HUB_BROWSE_WHEEL_THRESH;
      pcHubBrowseStep(-1);
    }
  }, { passive: false, capture: true });

  pcBrowseEl.addEventListener("click", (e) => {
    if (e.target === pcBrowseEl || e.target === pcBrowseStage) pcHubBrowseClose();
  });

  pcBrowseCloseBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    pcHubBrowseClose();
  });

  pcBrowseCollectBtn.addEventListener("click", async (e) => {
    e.stopPropagation();
    const item = pcHubBrowseCurrentItem();
    if (!item || pcHubBrowseState.view !== "gallery") return;
    pcBrowseCollectBtn.disabled = true;
    pcBrowseCollectBtn.textContent = "…";
    try {
      await collectItems([item]);
      pcBrowseCollectBtn.textContent = "Added";
    } catch (_) {
      pcBrowseCollectBtn.textContent = "Failed";
      pcBrowseCollectBtn.disabled = false;
      setTimeout(() => {
        if (pcHubBrowseIsOpen()) pcBrowseCollectBtn.textContent = "Collect";
      }, 2000);
    }
  });

  pcBrowseDownloadBtn.addEventListener("click", async (e) => {
    e.stopPropagation();
    const item = pcHubBrowseCurrentItem();
    if (!item) return;
    const original = pcBrowseDownloadBtn.textContent;
    pcBrowseDownloadBtn.disabled = true;
    pcBrowseDownloadBtn.textContent = "…";
    try {
      await downloadSingleItem(item, pcHubBrowseState.index);
      pcBrowseDownloadBtn.textContent = original;
    } catch (_) {
      pcBrowseDownloadBtn.textContent = "Failed";
      setTimeout(() => {
        pcBrowseDownloadBtn.textContent = original;
      }, 2000);
    }
    pcBrowseDownloadBtn.disabled = false;
  });

  pcBrowseOpenTabBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    const item = pcHubBrowseCurrentItem();
    if (!item || !item.src) return;
    if (chrome.tabs && chrome.tabs.create) chrome.tabs.create({ url: item.src });
  });
}

async function pcHubFetchBlob(url) {
  // credentials: "include" so login-gated media (session cookies) has a chance
  // to fetch successfully — extension-page fetch() defaults to same-origin,
  // which would silently fail for cross-origin authenticated media.
  const res = await fetch(url, { credentials: "include" });
  if (!res.ok) throw new Error(`fetch failed: ${res.status}`);
  return res.blob();
}

async function pcHubBlobBytes(blob) {
  return new Uint8Array(await blob.arrayBuffer());
}

function pcHubWantsConversion(item) {
  return item.type === "image" && document.getElementById("chkConvertPng").checked;
}

// Revokes a blob: URL once chrome.downloads reports that download finished
// (complete or interrupted) — safer than a short fixed timeout for large
// files. The 5-minute fallback is NOT protection against the side panel
// being closed mid-download: closing the panel destroys this document,
// which kills the blob: URL and this pending timer/listener together
// regardless. The fallback only guards against chrome.downloads.onChanged
// simply not firing a terminal state while the panel stays open.
function pcHubRevokeWhenDone(downloadId, url) {
  const fallback = setTimeout(() => URL.revokeObjectURL(url), 5 * 60 * 1000);
  function onChanged(delta) {
    if (delta.id !== downloadId) return;
    if (delta.state && (delta.state.current === "complete" || delta.state.current === "interrupted")) {
      clearTimeout(fallback);
      chrome.downloads.onChanged.removeListener(onChanged);
      URL.revokeObjectURL(url);
    }
  }
  chrome.downloads.onChanged.addListener(onChanged);
}

async function downloadSingleItem(item, index) {
  const settings = await pcHubGetSettings();
  const convert = pcHubWantsConversion(item);
  let filename = pcHubFilenameFromUrl(item.src, index);

  if (!convert) {
    // No conversion needed — let Chrome fetch item.src directly (normal
    // cookies/Referer handling, nothing buffered in extension memory).
    await chrome.downloads.download({
      url: item.src,
      filename: pcHubRoutedPath(filename, settings.downloadFolder),
      saveAs: settings.useSaveAsPrompt,
    });
    return;
  }

  let blob = await pcHubFetchBlob(item.src);
  blob = await pcHubConvertImageToPng(blob);
  filename = filename.replace(/\.[a-z0-9]+$/i, "") + ".png";
  const url = URL.createObjectURL(blob);
  const downloadId = await chrome.downloads.download({
    url,
    filename: pcHubRoutedPath(filename, settings.downloadFolder),
    saveAs: settings.useSaveAsPrompt,
  });
  pcHubRevokeWhenDone(downloadId, url);
}

function renderTile(item, { collectBtn, removeBtn, downloadBtn, index, view } = {}) {
  const tile = document.createElement("div");
  tile.className = "pc-tile";
  if (view) {
    tile.dataset.src = item.src;
    tile.dataset.index = String(index);
    tile.setAttribute("role", "option");
    const on = pcHubSelection[view].keys.has(item.src);
    tile.classList.toggle("is-selected", on);
    tile.setAttribute("aria-selected", String(on));
    // The whole tile (image/video included) selects; its own pill buttons keep their action.
    // detail > 1 skips the second click of a double-click so selection isn't toggled off before browse opens.
    tile.addEventListener("click", (e) => {
      if (e.target.closest("button")) return;
      if (e.detail > 1) return;
      e.preventDefault();
      pcHubOnTileClick(view, index, e);
    });
    tile.addEventListener("dblclick", (e) => {
      if (e.target.closest("button")) return;
      e.preventDefault();
      pcHubBrowseOpen(view, index);
    });
  }

  const isArticleCard =
    item.type === "article" ||
    item.type === "page" ||
    item.type === "link" ||
    item.type === "pdf" ||
    pcHubItemCategory(item) === "article";
  if (isArticleCard && !/\.(png|jpe?g|gif|webp|avif|mp4|webm|mov)(\?|$)/i.test(item.src || "")) {
    const card = document.createElement("div");
    card.className = "pc-tile__article";
    const label = document.createElement("div");
    label.className = "pc-tile__article-title";
    label.textContent = item.title || item.pageTitle || item.src || "Link";
    const urlLine = document.createElement("div");
    urlLine.className = "pc-tile__article-url";
    urlLine.textContent = item.src || "";
    card.appendChild(label);
    card.appendChild(urlLine);
    tile.title = item.src || "";
    tile.appendChild(card);
    const badge = document.createElement("span");
    badge.className = "pc-tile__badge";
    badge.textContent = item.type === "pdf" ? "PDF" : "LINK";
    tile.appendChild(badge);
  } else {
    // HLS/DASH playlists don't play in a bare <video>; show the poster still instead.
    const usePoster = item.type === "video" && item.stream && item.posterUrl;
    const media = item.type === "video" && !usePoster ? document.createElement("video") : document.createElement("img");
    media.src = usePoster ? item.posterUrl : item.src;
    if (item.type === "video" && !usePoster) {
      media.muted = true;
      media.setAttribute("playsinline", "");
      if (item.posterUrl) media.poster = item.posterUrl;
    } else {
      media.loading = "lazy";
    }
    // Guessed full-size URLs (thumb→full heuristics) may not exist — fall back to
    // the URL the page actually showed, once.
    if (item.fallbackSrc) {
      media.addEventListener("error", () => {
        if (media.src !== item.fallbackSrc) media.src = item.fallbackSrc;
      }, { once: true });
    }
    tile.title = [item.ext && item.ext.toUpperCase(), item.width && item.height ? `${item.width}×${item.height}` : "", item.source].filter(Boolean).join(" · ");
    tile.appendChild(media);
    if (item.stream || item.type === "video") {
      const badge = document.createElement("span");
      badge.className = "pc-tile__badge";
      badge.textContent = item.stream ? (/\.mpd/i.test(item.src) ? "DASH" : "HLS") : "VIDEO";
      tile.appendChild(badge);
    }
  }

  if (collectBtn) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pc-tile__collect";
    btn.textContent = "Collect";
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      btn.textContent = "…";
      try {
        await addCollected(item);
        btn.textContent = "Added";
      } catch (_) {
        // e.g. storage quota: say so, and let the user try again.
        btn.textContent = "Failed";
        setTimeout(() => {
          btn.textContent = "Collect";
          btn.disabled = false;
        }, 2000);
      }
    });
    tile.appendChild(btn);
  }

  if (downloadBtn) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pc-tile__collect";
    btn.textContent = "Download";
    // Stays at the default bottom-right; Remove (below) moves to top-right
    // instead of sharing this corner, since both won't fit side by side on
    // a ~96px tile without clipping.
    btn.addEventListener("click", async () => {
      const original = btn.textContent;
      btn.disabled = true;
      btn.textContent = "…";
      try {
        await downloadSingleItem(item, index ?? 0);
      } catch (e) {
        btn.textContent = "Failed";
        setTimeout(() => {
          btn.textContent = original;
          btn.disabled = false;
        }, 2000);
        return;
      }
      btn.textContent = original;
      btn.disabled = false;
    });
    tile.appendChild(btn);
  }

  if (removeBtn) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pc-tile__collect";
    btn.textContent = "Remove";
    btn.style.bottom = "auto";
    btn.style.top = "var(--pc-space-2)";
    btn.addEventListener("click", async () => {
      try {
        await removeCollected(item.src);
      } catch (_) {
        /* re-render below shows what is actually stored */
      }
      renderCollected();
    });
    tile.appendChild(btn);
  }

  return tile;
}

async function renderCollected() {
  const grid = document.getElementById("collectedGrid");
  const empty = document.getElementById("collectedEmpty");
  const statusEl = document.getElementById("collectedStatus");
  const pager = document.getElementById("collectedPager");
  await pcHubEnsureCollectedPageSize();
  let items = await getCollected();
  const backfilled = pcHubBackfillCollectedAddedAt(items);
  items = backfilled.items;
  if (backfilled.dirty) {
    try {
      await chrome.storage.local.set({ [STORAGE_KEY_COLLECTED]: items });
    } catch (_) {
      /* keep in-memory stamps even if persist fails */
    }
  }
  pcHubCollectedItems = items;
  pcHubFillCollectedSources(items);
  pcHubSyncCollectedPageSizeSelect();
  pcHubSyncCollectedSortSelect();
  const { list: visible, pageItems, start, totalPages } = pcHubCollectedPageItems();
  pcHubPruneSelection("collected");
  grid.innerHTML = "";
  // Absolute indices so Shift+click / browse stay aligned with the full filtered list.
  pageItems.forEach((item, i) =>
    grid.appendChild(renderTile(item, { removeBtn: true, downloadBtn: true, index: start + i, view: "collected" })),
  );
  empty.style.display = items.length ? "none" : "block";
  if (pager) {
    pager.hidden = !items.length || totalPages <= 1;
    const info = document.getElementById("collectedPageInfo");
    if (info) info.textContent = `${(pcHubViewPrefs.collected.page || 0) + 1} / ${totalPages}`;
    const prevBtn = document.getElementById("collectedPrevBtn");
    const nextBtn = document.getElementById("collectedNextBtn");
    if (prevBtn) prevBtn.disabled = (pcHubViewPrefs.collected.page || 0) <= 0;
    if (nextBtn) nextBtn.disabled = (pcHubViewPrefs.collected.page || 0) >= totalPages - 1;
  }
  if (statusEl && !/Fetching|Building|Downloaded|ZIP|failed/i.test(statusEl.textContent || "")) {
    const filtered =
      !!pcHubViewPrefs.collected.filter || !!pcHubViewPrefs.collected.source;
    if (!items.length) {
      statusEl.textContent = "";
    } else if (filtered && visible.length !== items.length) {
      const site = pcHubViewPrefs.collected.source;
      statusEl.textContent = site
        ? `Showing ${visible.length} of ${items.length} · ${site}`
        : `Showing ${visible.length} of ${items.length}`;
    } else if (totalPages > 1) {
      const from = start + 1;
      const to = start + pageItems.length;
      statusEl.textContent = `${from}–${to} of ${items.length}`;
    } else {
      statusEl.textContent = "";
    }
  }
  pcHubSyncSelectionUi("collected");
  if (typeof pcHubBrowseIsOpen === "function" && pcHubBrowseIsOpen() && pcHubBrowseState.view === "collected") {
    pcHubBrowseRender();
  }
}

async function downloadAllCollected() {
  // Zip all follows the Collected filter/sort (same tiles the grid shows).
  await zipItems(pcHubViewItems("collected"));
}

// One .zip of the given items (Zip all / Zip selected).
async function zipItems(items) {
  const statusEl = document.getElementById("collectedStatus");
  const btns = ["btnDownloadAll", "btnZipSelected"].map((id) => document.getElementById(id));
  if (!items.length) {
    statusEl.textContent = "Nothing to download.";
    return;
  }

  btns.forEach((b) => (b.disabled = true));
  // Re-derive from the live selection (it may have changed while zipping).
  const restore = () => pcHubSyncSelectionUi("collected");
  const usedNames = new Set();
  const entries = [];
  let failed = 0;

  for (let i = 0; i < items.length; i++) {
    statusEl.textContent = `Fetching ${i + 1}/${items.length}…`;
    const item = items[i];
    try {
      let blob = await pcHubFetchBlob(item.src);
      let name = pcHubFilenameFromUrl(item.src, i);
      if (pcHubWantsConversion(item)) {
        blob = await pcHubConvertImageToPng(blob);
        name = name.replace(/\.[a-z0-9]+$/i, "") + ".png";
      }
      while (usedNames.has(name)) name = `dup-${i}-${name}`;
      usedNames.add(name);
      entries.push({ name, data: await pcHubBlobBytes(blob) });
    } catch (e) {
      failed += 1;
    }
  }

  if (!entries.length) {
    statusEl.textContent = "All downloads failed — nothing to zip.";
    restore();
    return;
  }

  statusEl.textContent = "Building ZIP…";
  const settings = await pcHubGetSettings();
  const zipBlob = pcHubBuildZip(entries);
  const zipUrl = URL.createObjectURL(zipBlob);
  const zipName = `powercore-hub-collected-${pcHubDateStamp()}.zip`;
  try {
    const downloadId = await chrome.downloads.download({
      url: zipUrl,
      filename: pcHubRoutedPath(zipName, settings.downloadFolder),
      saveAs: settings.useSaveAsPrompt,
    });
    pcHubRevokeWhenDone(downloadId, zipUrl);
    statusEl.textContent = failed
      ? `Downloaded ${entries.length} item(s), ${failed} failed.`
      : `Downloaded ${entries.length} item(s).`;
  } catch (e) {
    URL.revokeObjectURL(zipUrl);
    statusEl.textContent = `ZIP download failed: ${(e && e.message) || e}`;
  } finally {
    restore();
  }
}

document.getElementById("btnDownloadAll").addEventListener("click", downloadAllCollected);
document.getElementById("btnZipSelected").addEventListener("click", () => zipItems(pcHubSelectedItems("collected")));
document.getElementById("btnRemoveSelected").addEventListener("click", removeSelectedCollected);
document.getElementById("btnCollectedSelectAll").addEventListener("click", () => pcHubToggleSelectAll("collected"));
document.getElementById("btnGallerySelectAll").addEventListener("click", () => pcHubToggleSelectAll("gallery"));
document.getElementById("btnCollectSelected").addEventListener("click", () => collectItems(pcHubSelectedItems("gallery")));
document.getElementById("btnCollectAll").addEventListener("click", () => collectItems(pcHubViewItems("gallery")));
["galleryFilter", "gallerySort"].forEach((id) => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("change", () => pcHubApplyViewPrefs("gallery"));
});
["collectedFilter", "collectedSort", "collectedSource"].forEach((id) => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("change", () => pcHubApplyViewPrefs("collected"));
});
{
  const prevBtn = document.getElementById("collectedPrevBtn");
  const nextBtn = document.getElementById("collectedNextBtn");
  if (prevBtn) prevBtn.addEventListener("click", () => pcHubCollectedSetPage(-1));
  if (nextBtn) nextBtn.addEventListener("click", () => pcHubCollectedSetPage(1));
  const pageSizeEl = document.getElementById("collectedPageSize");
  if (pageSizeEl) {
    pageSizeEl.addEventListener("change", () => pcHubCollectedApplyPageSize(pageSizeEl.value));
  }
}

async function scanActiveTab() {
  const statusEl = document.getElementById("galleryStatus");
  const grid = document.getElementById("galleryGrid");
  const empty = document.getElementById("galleryEmpty");
  statusEl.textContent = "Scanning…";
  grid.innerHTML = "";
  document.getElementById("btnResolveFull").hidden = true;
  document.getElementById("galleryRuleSuggestions").hidden = true;

  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || tab.id == null) {
      statusEl.textContent = "No active tab.";
      return;
    }

    // Every frame: embedded players and galleries often live in iframes. One
    // unscriptable subframe (e.g. an ad frame an adblocker turned into an error
    // page) rejects the whole allFrames call — fall back to the top frame then.
    const runScan = async (target) => {
      await chrome.scripting.executeScript({ target, files: ["media-scan-lib.js", "content-scan.js"] });
      return chrome.scripting.executeScript({
        target,
        func: () => (window.pcHubScanPageMedia ? window.pcHubScanPageMedia() : { items: [] }),
      });
    };
    let frames;
    let topOnly = false;
    try {
      frames = await runScan({ tabId: tab.id, allFrames: true });
    } catch (_) {
      frames = await runScan({ tabId: tab.id });
      topOnly = true;
    }
    const result = pcHubMediaScan.mergeFrameScans((frames || []).map((f) => f && f.result));

    const pageUrl = result.pageUrl || tab.url;
    const pageTitle = result.pageTitle || tab.title;
    pcHubScanState = { tabUrl: tab.url, topOnly, items: result.items.map((item) => ({ ...item, pageUrl, pageTitle })), suggestions: result.suggestions };
    pcHubSelection.gallery.keys.clear();
    pcHubSelection.gallery.anchor = -1;
    renderScanResults();
  } catch (e) {
    // host_permissions (http://*/*, https://*/*) covers scripting injection on any
    // normal page regardless of click history — a failure here is almost always a
    // page Chrome itself blocks extensions on (chrome://, the Web Store, PDF viewer).
    const msg = (e && e.message) || String(e);
    statusEl.textContent = `Scan failed: ${msg} — this page may be one Chrome blocks extensions on (chrome://, Web Store, built-in PDF viewer).`;
  }
}

// Last scan, so Resolve / Apply-rule can re-render without re-injecting.
let pcHubScanState = { tabUrl: "", items: [], suggestions: [] };
const PC_HUB_URL_RULES_KEY = "pcHubUrlRules";
const PC_HUB_RESOLVE_MAX = 60;

function pcHubPendingDetailItems() {
  return pcHubScanState.items.filter((i) => i.type === "image" && i.detailPageUrl && !i.resolved);
}

function renderScanResults() {
  const statusEl = document.getElementById("galleryStatus");
  const grid = document.getElementById("galleryGrid");
  const empty = document.getElementById("galleryEmpty");
  const raw = pcHubScanState.items;
  const items = pcHubViewItems("gallery");
  grid.innerHTML = "";
  const images = raw.filter((i) => pcHubItemCategory(i) === "image").length;
  const videos = raw.filter((i) => pcHubItemCategory(i) === "video").length;
  const articles = raw.filter((i) => pcHubItemCategory(i) === "article").length;
  const parts = [];
  if (images) parts.push(`${images} image`);
  if (videos) parts.push(`${videos} video`);
  if (articles) parts.push(`${articles} article`);
  const other = raw.length - images - videos - articles;
  if (other > 0) parts.push(`${other} other`);
  let status = raw.length
    ? `${raw.length} item(s) found` + (parts.length ? ` (${parts.join(", ")})` : "")
    : "No media found on this page.";
  if (pcHubViewPrefs.gallery.filter && raw.length) {
    status += items.length ? ` — showing ${items.length}` : " — nothing matches this filter";
  }
  statusEl.textContent = status;
  if (pcHubScanState.topOnly) statusEl.textContent += " — scanned top frame only (an embedded frame blocked scanning).";
  empty.style.display = raw.length ? "none" : "block";
  pcHubPruneSelection("gallery");
  items.forEach((item, index) => grid.appendChild(renderTile(item, { collectBtn: true, index, view: "gallery" })));
  pcHubSyncSelectionUi("gallery");
  if (typeof pcHubBrowseIsOpen === "function" && pcHubBrowseIsOpen() && pcHubBrowseState.view === "gallery") {
    pcHubBrowseRender();
  }

  const pending = pcHubPendingDetailItems().length;
  const resolveBtn = document.getElementById("btnResolveFull");
  resolveBtn.hidden = !pending;
  resolveBtn.textContent = `Resolve full-size (${Math.min(pending, PC_HUB_RESOLVE_MAX)} linked page${pending === 1 ? "" : "s"})`;
  renderRuleSuggestions();
}

// Thumbnails that link to a same-origin detail page: fetch each page and swap
// in its og:image / og:video / main image. Opt-in (button) because it fetches
// one page per thumbnail with your cookies, like opening each link.
async function resolveDetailPages() {
  const btn = document.getElementById("btnResolveFull");
  const statusEl = document.getElementById("galleryStatus");
  const pending = pcHubPendingDetailItems().slice(0, PC_HUB_RESOLVE_MAX);
  if (!pending.length) return;
  btn.disabled = true;
  const byPage = new Map();
  pending.forEach((it) => byPage.set(it.detailPageUrl, (byPage.get(it.detailPageUrl) || []).concat(it)));
  const pages = Array.from(byPage.keys());
  let done = 0;
  let upgraded = 0;
  const known = new Set(pcHubScanState.items.map((i) => pcHubDedupeKey(i.src)));
  // Many sites give every page the same default og:image (logo / banner):
  // never swap a thumb for the scanned page's own og:image, nor for a URL
  // that several different detail pages all return.
  const siteDefaults = new Set(
    pcHubScanState.items.filter((i) => i.source === "meta").map((i) => pcHubDedupeKey(i.src)),
  );
  const found = new Map();
  async function worker() {
    while (pages.length) {
      const page = pages.shift();
      try {
        const res = await fetch(page, { credentials: "include" });
        if (res.ok) found.set(page, pcHubMediaScan.parseDetailPageMedia(await res.text(), page));
      } catch (_) {}
      done += 1;
      statusEl.textContent = `Resolving ${done}/${byPage.size}…`;
    }
  }
  await Promise.all([worker(), worker(), worker(), worker()]);
  const hits = new Map();
  found.forEach((m) => {
    if (!m) return;
    const k = pcHubDedupeKey(m.url);
    hits.set(k, (hits.get(k) || 0) + 1);
  });
  for (const [page, list] of byPage) {
    const media = found.get(page);
    const mediaKey = media ? pcHubDedupeKey(media.url) : "";
    const usable = media && !siteDefaults.has(mediaKey) && (hits.get(mediaKey) || 0) < 3;
    for (const it of list) {
      it.resolved = true;
      if (usable && media.url !== it.src && !known.has(mediaKey)) {
        known.add(mediaKey);
        it.thumbUrl = it.src;
        it.fallbackSrc = it.fallbackSrc || it.src;
        // Keep the tile selected across the URL swap.
        if (pcHubSelection.gallery.keys.delete(it.src)) pcHubSelection.gallery.keys.add(media.url);
        it.src = media.url;
        it.type = media.type;
        it.ext = (media.url.split(/[?#]/)[0].match(/\.([a-z0-9]{2,5})$/i) || [, ""])[1].toLowerCase();
        it.source = "detail-page";
        upgraded += 1;
      }
    }
  }
  btn.disabled = false;
  renderScanResults();
  statusEl.textContent += ` — ${upgraded} upgraded from linked pages.`;
}

async function pcHubGetUrlRules() {
  const data = await chrome.storage.local.get(PC_HUB_URL_RULES_KEY);
  return Array.isArray(data[PC_HUB_URL_RULES_KEY]) ? data[PC_HUB_URL_RULES_KEY] : [];
}

async function pcHubSetUrlRules(rules) {
  await chrome.storage.local.set({ [PC_HUB_URL_RULES_KEY]: rules });
  renderUrlRules();
}

function pcHubHostOf(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch (_) {
    return "";
  }
}

function renderRuleSuggestions() {
  const box = document.getElementById("galleryRuleSuggestions");
  box.innerHTML = "";
  const host = pcHubHostOf(pcHubScanState.tabUrl);
  if (!host || !pcHubScanState.suggestions.length) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  const lead = document.createElement("span");
  lead.className = "pc-hint";
  lead.textContent = `Thumbnail URLs on ${host} look shrinkable:`;
  box.appendChild(lead);
  pcHubScanState.suggestions.forEach((s) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "pc-btn";
    b.textContent = `Apply: ${s.label}`;
    b.addEventListener("click", async () => {
      b.disabled = true;
      const rules = await pcHubGetUrlRules();
      rules.push({ domain: host, label: s.label, mode: s.mode, replaceFrom: s.replaceFrom, replaceTo: s.replaceTo, enabled: true });
      await pcHubSetUrlRules(rules);
      await scanActiveTab();
    });
    box.appendChild(b);
  });
}

async function renderUrlRules() {
  const list = document.getElementById("urlRulesList");
  if (!list) return;
  const rules = await pcHubGetUrlRules();
  list.innerHTML = "";
  document.getElementById("urlRulesEmpty").style.display = rules.length ? "none" : "block";
  rules.forEach((r, idx) => {
    const row = document.createElement("div");
    row.className = "pc-settings-row";
    const text = document.createElement("span");
    text.textContent = `${r.domain} — ${r.label || r.replaceFrom + " → " + r.replaceTo}`;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "pc-btn";
    rm.textContent = "Remove";
    rm.style.marginLeft = "auto";
    rm.addEventListener("click", async () => {
      const cur = await pcHubGetUrlRules();
      cur.splice(idx, 1);
      await pcHubSetUrlRules(cur);
    });
    row.append(text, rm);
    list.appendChild(row);
  });
}

document.getElementById("btnScanTab").addEventListener("click", scanActiveTab);
document.getElementById("btnResolveFull").addEventListener("click", resolveDetailPages);
renderUrlRules();

// --- Tools tab: quick settings ---

async function initToolsTab() {
  const settings = await pcHubGetSettings();
  const elConvertDefault = document.getElementById("setConvertPngDefault");
  const elFolder = document.getElementById("setDownloadFolder");
  const elOrg = document.getElementById("setOrganizationName");
  const elSaveAs = document.getElementById("setUseSaveAsPrompt");
  const elDocSort = document.getElementById("setDocumentExportSortByDomain");

  elConvertDefault.checked = settings.convertToPngDefault;
  elFolder.value = settings.downloadFolder;
  if (elOrg) elOrg.value = settings.organizationName || "powercore";
  elSaveAs.checked = settings.useSaveAsPrompt;
  if (elDocSort) elDocSort.checked = settings.documentExportSortByDomain !== false;

  // Collected tab's own checkbox starts at the persisted default; toggling it
  // during a session is a one-off override, not written back here — only the
  // Tools tab's checkbox changes the persisted default.
  document.getElementById("chkConvertPng").checked = settings.convertToPngDefault;

  elConvertDefault.addEventListener("change", () => {
    pcHubSetSetting("convertToPngDefault", elConvertDefault.checked);
    document.getElementById("chkConvertPng").checked = elConvertDefault.checked;
  });

  elFolder.addEventListener("change", () => {
    const sanitized = pcHubSanitizeFolder(elFolder.value);
    elFolder.value = sanitized;
    pcHubSetSetting("downloadFolder", sanitized);
  });

  if (elOrg) {
    elOrg.addEventListener("change", () => {
      const raw = String(elOrg.value || "").trim() || "powercore";
      const slug = raw.toLowerCase().replace(/[^a-z0-9]+/g, "").slice(0, 64) || "powercore";
      elOrg.value = slug;
      pcHubSetSetting("organizationName", slug);
    });
  }

  elSaveAs.addEventListener("change", () => {
    pcHubSetSetting("useSaveAsPrompt", elSaveAs.checked);
  });

  if (elDocSort) {
    elDocSort.addEventListener("change", () => {
      pcHubSetSetting("documentExportSortByDomain", elDocSort.checked);
    });
  }

}

initToolsTab();

// --- Ask tab: Leo-style sidebar chat + shared Vault prefs ---------------

// In-session transcript, mirrored into shared history (chat_contract.history)
// via the daemon once a turn completes — Vault/PC-Notes own the durable rails,
// Hub is just another writer with source: "hub".
let pcHubAskMessages = [];
let pcHubAskBusy = false;
/** Bumped on New chat so in-flight stream/typewriter finishAskTurn is ignored. */
let pcHubAskGeneration = 0;
let pcHubPrefsWritable = false;
let pcHubActiveChatId = null;
let pcHubHistoryHydrated = false;
/** Open Vincent sessions in this panel (paginate — do not wipe on New chat). */
const PC_HUB_OPEN_TABS_KEY = "pcHubVincentOpenTabs";
const PC_HUB_OPEN_TABS_MAX = 12; // keep up to a dozen Vincent chats
const PC_HUB_OPEN_TABS_PAGE = 3; // readable pills per page; ‹ › + wheel through the rest
let pcHubOpenTabs = []; // [{ id, title }]
let pcHubOpenTabsPage = 0;
let pcHubOpenTabsReady = false;

// Browser Chrome tabs → Vincent context via composer dropdown only (syncs header focus icon).
const PC_HUB_BROWSER_TABS_MAX = 40;
let pcHubBrowserTabsCache = []; // [{ id, title, url }]
/** @type {"header"|"none"|"all"|"tabs"} header = header focus “current” (active browser tab) */
let pcHubBrowserAttachMode = "header";
/** @type {Set<number>} */
let pcHubBrowserAttachIds = new Set();
let pcHubOpenTabsWheelBound = false;
let pcHubBrowserTabsListenersBound = false;
/**
 * Parked live sessions so tab switch / close never cancels an in-flight ask.
 * Key = chat id. Active tab mirrors into this map on park.
 * Shape: { messages, busy, generation, pendingChipJob }
 */
const pcHubLiveById = new Map();

function pcHubIsoNow() {
  try {
    return new Date().toISOString();
  } catch (_) {
    return "";
  }
}

function pcHubMintChatId() {
  return (
    (typeof crypto !== "undefined" && crypto.randomUUID && crypto.randomUUID()) ||
    `hub-${Date.now()}-${Math.random().toString(16).slice(2)}`
  );
}

/** Ensure the visible thread has a stable id before send / park. */
function pcHubEnsureActiveChatId() {
  if (!pcHubActiveChatId) {
    pcHubActiveChatId = pcHubMintChatId();
  }
  pcHubEnsureOpenTabEntry(pcHubActiveChatId, pcHubTitleFromMessages(pcHubAskMessages));
  return pcHubActiveChatId;
}

function pcHubSnapshotActiveToLive() {
  if (!pcHubActiveChatId) return;
  pcHubLiveById.set(pcHubActiveChatId, {
    messages: pcHubAskMessages,
    busy: !!pcHubAskBusy,
    generation: pcHubAskGeneration,
    pendingChipJob: pcHubPendingChipJob || "",
  });
}

function pcHubAskStillCurrent(chatId, askGen) {
  if (askGen == null) return true;
  if (chatId && chatId === pcHubActiveChatId) {
    return askGen === pcHubAskGeneration;
  }
  if (chatId && pcHubLiveById.has(chatId)) {
    return askGen === pcHubLiveById.get(chatId).generation;
  }
  return false;
}

function pcHubMessagesBagFor(chatId) {
  if (chatId && chatId === pcHubActiveChatId) return pcHubAskMessages;
  const live = chatId && pcHubLiveById.get(chatId);
  return live ? live.messages : null;
}

/** Persist any chat id (active or parked) without forcing UI focus. */
function pcHubPersistChatMessages(chatId, messagesIn) {
  if (!chatId) return;
  const messages = (messagesIn || [])
    .filter((m) => !m.pending && !m.error)
    .map((m) => {
      const out = { role: m.role, content: pcHubSafeChatText(m.content) };
      if (m.thinking) out.thinking = pcHubSafeChatText(m.thinking);
      if (m.at) out.at = m.at;
      return out;
    });
  if (!messages.length) return;
  const title = pcHubTitleFromMessages(messages);
  pcHubChatHistoryUpsert(chatId, { messages, source: "hub", title });
  pcHubEnsureOpenTabEntry(chatId, title);
  pcHubPersistOpenTabs();
  pcHubRenderOpenTabs();
}
// Default true — matches PC-Notes' assistantIncludeThinkingInCompletion
// default (DEFAULT_SHOW_THINKING in chat_contract.ui_prefs) until the real
// shared value loads from the daemon.
let pcHubShowThinking = true;
let pcHubShowThinkingLoaded = false;
let pcHubShowThinkingUserSet = false; // once true, the background loader must never overwrite it

// Markdown subset lives in markdown-subset.js.

// --- Thinking / chain-of-thought split (I6) --------------------------------
// Port of chat_contract.thinking.parse_assistant_thinking (same tag set,
// same earliest-match/case-insensitive semantics) — finished-completion
// only, no streaming variant, since /v1/quickask/ask is non-stream today.

const PC_HUB_THINK_OPEN_TAGS = ["<think>", "<thinking>", "<thought>"];
const PC_HUB_THINK_CLOSE_TAGS = ["</think>", "</thinking>", "</thought>"];

function pcHubFindThinkTag(haystack, tags, start) {
  let best = null;
  const lower = haystack.toLowerCase();
  for (const tag of tags) {
    const idx = lower.indexOf(tag.toLowerCase(), start || 0);
    if (idx < 0) continue;
    if (best === null || idx < best.index) best = { index: idx, length: tag.length };
  }
  return best;
}

function pcHubParseAssistantThinking(raw) {
  // Coalesce *all* think fences (Featherless/Qwen wraps each reasoning delta).
  // A single first-fence split leaves the rest as visible `<think>` soup.
  const text = String(raw == null ? "" : raw);
  if (!text) return { thinking: "", answer: "", hadThinking: false };

  const thinkingParts = [];
  const answerParts = [];
  let pos = 0;
  let had = false;
  const n = text.length;

  while (pos < n) {
    const openHit = pcHubFindThinkTag(text, PC_HUB_THINK_OPEN_TAGS, pos);
    if (!openHit) {
      const remainder = text.slice(pos);
      if (!had) {
        const closeOnly = pcHubFindThinkTag(remainder, PC_HUB_THINK_CLOSE_TAGS);
        if (closeOnly && closeOnly.index > 0) {
          return {
            thinking: remainder.slice(0, closeOnly.index).trim(),
            answer: remainder.slice(closeOnly.index + closeOnly.length).trim(),
            hadThinking: true,
          };
        }
      }
      answerParts.push(remainder);
      break;
    }
    if (openHit.index > pos) answerParts.push(text.slice(pos, openHit.index));
    had = true;
    const after = openHit.index + openHit.length;
    const closeHit = pcHubFindThinkTag(text, PC_HUB_THINK_CLOSE_TAGS, after);
    if (!closeHit) {
      thinkingParts.push(text.slice(after));
      break;
    }
    thinkingParts.push(text.slice(after, closeHit.index));
    pos = closeHit.index + closeHit.length;
  }

  return {
    thinking: thinkingParts.join("").trim(),
    answer: answerParts.join("").trim(),
    hadThinking: had,
  };
}

// Port of chat_contract.reply_sanitize.finalize_assistant_reply — recover a
// paste fence from thinking when the answer channel is empty.
const PC_HUB_EMPTY_ANSWER_NOTICE =
  "(no visible answer — model stayed in thinking; ask again for a paste-ready block)";
const PC_HUB_MIN_RECOVERED_CHARS = 40;
const PC_HUB_PLANNING_LINE_RE =
  /^\s*(?:identity\s*[—\-]\s*as\s+is\.?|priority\s+stack\s*[—\-]\s*as\s+is\.?|where\s+to\s+add\s+it\??|let\s+me\s+(?:write|think|reconsider|reconstruct|outline)\b.*|best\s+response\s*:|full\s+ruleset\s*:|one\s+concern\s*:|actually[,:]?\s+looking\s+(?:more\s+)?carefully|i(?:'| a)?ll\s+(?:write|reconstruct|output)\b.*|#{1,6}\s*thinking\b.*)\s*$/i;

function pcHubStripPlanningPreamble(text) {
  const raw = String(text || "");
  if (!raw) return raw;
  const lines = raw.split(/(?<=\n)/);
  let i = 0;
  while (i < lines.length) {
    const body = lines[i].replace(/\r?\n$/, "");
    if (!body.trim()) {
      i += 1;
      continue;
    }
    if (PC_HUB_PLANNING_LINE_RE.test(body)) {
      i += 1;
      continue;
    }
    break;
  }
  return lines.slice(i).join("").replace(/^[\n\r]+/, "");
}

function pcHubExtractLastFencedBlock(text) {
  const raw = String(text || "");
  if (!raw) return "";
  const re = /```[^\n`]*\n([\s\S]*?)```/g;
  let m;
  let last = "";
  while ((m = re.exec(raw))) {
    const body = String(m[1] || "").trim();
    if (body.length >= PC_HUB_MIN_RECOVERED_CHARS) last = body;
  }
  if (last) return last;
  const openIdx = raw.lastIndexOf("```");
  if (openIdx < 0) return "";
  const after = raw.slice(openIdx + 3);
  const nl = after.indexOf("\n");
  if (nl < 0) return "";
  const body = after.slice(nl + 1).trim();
  return body.length >= PC_HUB_MIN_RECOVERED_CHARS ? body : "";
}

function pcHubLooksLikeDocumentArtifact(text) {
  const t = String(text || "");
  if (!t) return false;
  if (/^#\s+\S/.test(t)) return true;
  if ((t.match(/\n## /g) || []).length >= 2) return true;
  return false;
}

function pcHubRecoverAnswerFromThinking(thinking) {
  const t = String(thinking || "").trim();
  if (!t) return "";
  const fenced = pcHubExtractLastFencedBlock(t);
  if (fenced) return fenced;
  const cleaned = pcHubStripPlanningPreamble(t).trim();
  if (cleaned.length >= PC_HUB_MIN_RECOVERED_CHARS && pcHubLooksLikeDocumentArtifact(cleaned)) {
    return cleaned;
  }
  return "";
}

function pcHubFinalizeAssistantReply(raw) {
  const parsed = pcHubParseAssistantThinking(raw);
  const thinking = String(parsed.thinking || "").trim();
  const had = !!parsed.hadThinking;
  let answer = had
    ? String(parsed.answer || "").trim()
    : String(parsed.answer || raw || "").trim();
  answer = pcHubStripPlanningPreamble(answer).trim();
  let recoveredFromThinking = false;
  let emptyNotice = false;
  if (!answer && thinking) {
    const promoted = pcHubRecoverAnswerFromThinking(thinking);
    if (promoted) {
      answer = promoted;
      recoveredFromThinking = true;
    } else {
      answer = PC_HUB_EMPTY_ANSWER_NOTICE;
      emptyNotice = true;
    }
  }
  return {
    thinking,
    answer,
    hadThinking: had || !!thinking,
    recoveredFromThinking,
    emptyNotice,
  };
}

// Leo-style empty-state chips. "browser" entries are an EXPLICIT job signal: clicking one fills the
// composer and, if sent unedited, runs the local page job (no Vault call). "general" entries are plain
// chat prompts. Typing a job-looking sentence by hand never auto-runs (see pcHubJobIntent).
const PC_HUB_ASK_SUGGESTIONS = [
  { label: "Scrape all offer links on this page as markdown", kind: "browser" },
  { label: "Collect every image on this page and zip them", kind: "browser" },
  { label: "Grab all webm videos on this tab and zip them", kind: "browser" },
  { label: "List every link on this page as markdown", kind: "browser" },
  { label: "Pull all offer URLs from pages 1–4", kind: "browser" },
  { label: "Export this page's links as markdown", kind: "browser" },
  { label: "Summarize what this page is about", kind: "general" },
  { label: "What's the TL;DR of this tab?", kind: "general" },
  { label: "Explain this error message in plain English", kind: "general" },
  { label: "Draft a reply to this thread", kind: "general" },
  { label: "What are the risks with this approach?", kind: "general" },
  { label: "Suggest 3 improvements for this page's copy", kind: "general" },
  { label: "Help me write a caption for this", kind: "general" },
];

// Labels that are explicit job chips (catalog "browser" entries + the tab-signal chips below).
const pcHubJobChipLabels = new Set(PC_HUB_ASK_SUGGESTIONS.filter((s) => s.kind === "browser").map((s) => s.label));
// Text a job chip put in the composer; sending exactly this text is the explicit "run it" signal.
let pcHubPendingChipJob = "";

function pcHubPickAskSuggestions(n) {
  const pool = PC_HUB_ASK_SUGGESTIONS.slice();
  for (let i = pool.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [pool[i], pool[j]] = [pool[j], pool[i]];
  }
  return pool.slice(0, n);
}

// Tab-context heuristic chips: cheap local signals only (link/media counts,
// pagination) — never Vault/an LLM — rank up to 4 labels, then
// pcHubBuildEmptyStateChips() pads any remainder from the catalog shuffle.
function pcHubRankChipsFromSignals(signals) {
  if (!signals || !signals.ok) return [];
  const ranked = [];
  const push = (label) => {
    if (!ranked.includes(label)) ranked.push(label);
  };
  const pushJob = (label) => {
    pcHubJobChipLabels.add(label);
    push(label);
  };
  if (signals.offerLinkCount > 0) {
    pushJob(`Scrape the ${signals.offerLinkCount} offer link${signals.offerLinkCount === 1 ? "" : "s"} on this page as markdown`);
  }
  if (signals.videoCount > 0) {
    pushJob(`Zip the ${signals.videoCount} video${signals.videoCount === 1 ? "" : "s"} on this page`);
  }
  if (signals.imageCount >= 4) {
    pushJob(`Zip the ${signals.imageCount} images on this page`);
  }
  if (signals.hasNextPage) {
    pushJob("Scrape links across this page and the next few pages");
  }
  if (ranked.length < 2 && signals.linkCount > 0) {
    pushJob(`List the ${signals.linkCount} links on this page as markdown`);
  }
  if (signals.host) {
    push(`Summarize this ${pcHubFormatHostLabel(signals.host)} page`);
  }
  return ranked.slice(0, 4);
}

function pcHubBuildEmptyStateChips(signals) {
  const heuristic = pcHubRankChipsFromSignals(signals);
  if (heuristic.length >= 4) return heuristic.slice(0, 4);
  const need = 4 - heuristic.length;
  const pad = pcHubPickAskSuggestions(need + PC_HUB_ASK_SUGGESTIONS.length)
    .map((s) => s.label)
    .filter((label) => !heuristic.includes(label))
    .slice(0, need);
  return heuristic.concat(pad);
}

// Chip set currently shown in the empty state — catalog-only at first paint,
// upgraded in place once (if ever) pcHubRefreshChipsFromTab() resolves.
// pcHubChipsRefreshStarted gates renderAskTranscript() to kick off at most
// one refresh per empty-state "session" — the refresh's own re-render would
// otherwise re-trigger itself forever.
let pcHubCurrentChips = null;
let pcHubLastTabSignals = null;
let pcHubChipsRefreshSeq = 0;
let pcHubChipsRefreshStarted = false;

function pcHubResetEmptyStateChips() {
  pcHubCurrentChips = null;
  pcHubLastTabSignals = null;
  pcHubChipsRefreshStarted = false;
  pcHubChipsRefreshSeq += 1; // invalidate any in-flight refresh from the old tab/session
}

// Queries the active tab (cheap, no injection) for chrome://-style
// not-injectable pages, then — only on a normal http(s) page — injects the
// counts-only page-tools read and re-renders the chip row with ranked
// picks. Any failure at any step just leaves the catalog-only chips in
// place; this never falls back to Vault/an LLM to invent chips.
async function pcHubRefreshChipsFromTab() {
  const seq = ++pcHubChipsRefreshSeq;
  if (pcHubAskMessages.length) return;
  if (typeof chrome === "undefined" || !chrome.tabs || typeof chrome.tabs.query !== "function") return;

  let tab = null;
  try {
    [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  } catch (_) {
    tab = null;
  }
  if (seq !== pcHubChipsRefreshSeq || pcHubAskMessages.length) return;

  const injectable = typeof pcHubTabIsInjectable === "function" ? pcHubTabIsInjectable(tab && tab.url) : false;
  if (!tab || tab.id == null || !injectable || typeof pcHubGetTabSignals !== "function") return;

  const signals = await pcHubGetTabSignals(tab.id);
  if (seq !== pcHubChipsRefreshSeq || pcHubAskMessages.length) return;
  if (!signals || !signals.ok) return;

  pcHubLastTabSignals = signals;
  pcHubCurrentChips = pcHubBuildEmptyStateChips(signals);
  renderAskTranscript();
}

function pcHubFillAskComposer(text, isJobChip) {
  const messageEl = document.getElementById("qaMessage");
  if (!messageEl) return;
  pcHubPendingChipJob = isJobChip ? text : "";
  messageEl.value = text;
  messageEl.focus();
  messageEl.selectionStart = messageEl.selectionEnd = messageEl.value.length;
  if (typeof syncAskSendEnabled === "function") syncAskSendEnabled();
}

// Display-only host label for empty-state chrome (line above chips + summarize
// chip). DNS hostnames arrive lowercase; title-case each dot segment so the
// UI reads "Search.Brave.Com" instead of "search.brave.com". IPv4/IPv6 stay as-is.
function pcHubFormatHostLabel(host) {
  const h = String(host || "").trim();
  if (!h) return "";
  if (/^\d{1,3}(\.\d{1,3}){3}$/.test(h) || h.includes(":")) return h;
  return h
    .split(".")
    .map((part) => (part ? part.charAt(0).toUpperCase() + part.slice(1) : part))
    .join(".");
}

function pcHubScrollTranscriptToEnd() {
  const el = document.getElementById("qaTranscript");
  if (el) el.scrollTop = el.scrollHeight;
}

function renderAskTranscript() {
  const el = document.getElementById("qaTranscript");
  if (!el) return;
  if (!pcHubAskMessages.length) {
    if (!pcHubCurrentChips) pcHubCurrentChips = pcHubPickAskSuggestions(4).map((s) => s.label);
    const chips = pcHubCurrentChips
      .map(
        (label) =>
          `<button type="button" class="pc-ask-chip" data-suggestion="${pcHubEscapeHtml(label)}"${pcHubJobChipLabels.has(label) ? ' data-job="1"' : ""}>${pcHubEscapeHtml(label)}</button>`
      )
      .join("");
    const hostRaw = pcHubLastTabSignals && pcHubLastTabSignals.ok ? pcHubLastTabSignals.host : "";
    const host = pcHubFormatHostLabel(hostRaw);
    const hostLine = host ? `<p class="pc-ask-empty-host pc-hint">${pcHubEscapeHtml(host)}</p>` : "";
    el.innerHTML = `
      <div class="pc-ask-empty pc-hint">
        ${hostLine}
        <div class="pc-ask-suggestions">${chips}</div>
      </div>`;
    el.querySelectorAll(".pc-ask-chip").forEach((btn) => {
      btn.addEventListener("click", () => pcHubFillAskComposer(btn.getAttribute("data-suggestion") || "", btn.getAttribute("data-job") === "1"));
    });
    if (!pcHubChipsRefreshStarted) {
      pcHubChipsRefreshStarted = true;
      pcHubRefreshChipsFromTab();
    }
    return;
  }
  el.innerHTML = pcHubAskMessages
    .map((m, i) => {
      if (m.role === "user") {
        const thumb =
          m.imageThumb && String(m.imageThumb).startsWith("data:image/")
            ? `<img class="pc-ask-bubble-thumb" src="${pcHubEscapeHtml(m.imageThumb)}" alt="" />`
            : "";
        return `<div class="pc-ask-turn pc-ask-turn--user"><div class="pc-ask-bubble">${thumb}${pcHubEscapeHtml(m.content)}</div></div>`;
      }
      if (m.pending) {
        const streamThink =
          pcHubShowThinking && m.thinking
            ? `<details class="pc-ask-thinking" open><summary>Thinking</summary><div class="pc-ask-thinking-body">${pcHubRenderMarkdownSubset(m.thinking)}</div></details>`
            : "";
        const pulseClass = m.chainPulse
          ? "pc-ask-assistant-text pc-hint pc-ask-pending-pulse pc-ask-chain-pulse"
          : "pc-ask-assistant-text pc-hint pc-ask-pending-pulse";
        const body = m.streaming
          ? `<div class="pc-ask-assistant-text pc-ask-assistant-text--streaming">${pcHubRenderMarkdownSubset(m.content || "")}<span class="pc-ask-caret" aria-hidden="true"></span></div>`
          : `<div class="${pulseClass}">${pcHubEscapeHtml(m.content || "Thinking…")}</div>`;
        return `<div class="pc-ask-turn pc-ask-turn--assistant pc-ask-turn--pending">${streamThink}${body}</div>`;
      }
      const extras = (m.extras || []).filter(Boolean).map(pcHubEscapeHtml).join("<br>");
      const errClass = m.error ? " pc-ask-assistant-text--error" : "";
      let upsell = "";
      if (m.upsell && pcHubIsTrustedUpsellUrl(m.upsell)) {
        upsell = `<div class="pc-hint"><a href="${pcHubEscapeHtml(m.upsell)}" target="_blank" rel="noopener">${pcHubEscapeHtml(m.upsell)}</a></div>`;
      }
      // Error/status strings are plain system text, not model markdown —
      // rendering the subset there would be pointless at best.
      const bodyHtml = m.error ? pcHubEscapeHtml(m.content || "") : pcHubRenderMarkdownSubset(m.content || "");
      const thinkingHtml =
        pcHubShowThinking && m.thinking
          ? `<details class="pc-ask-thinking"><summary>Thinking</summary><div class="pc-ask-thinking-body">${pcHubRenderMarkdownSubset(m.thinking)}</div></details>`
          : "";
      // Finished turns: Thinking always collapsed (no open attr).
      return `<div class="pc-ask-turn pc-ask-turn--assistant" data-idx="${i}">
        ${thinkingHtml}
        <div class="pc-ask-assistant-text${errClass}">${bodyHtml}</div>
        ${extras ? `<div class="pc-hint">${extras}</div>` : ""}
        ${upsell}
        <div class="pc-ask-actions">
          <button type="button" class="pc-ask-action" data-action="copy" data-idx="${i}" title="Copy">Copy</button>
          ${m.at ? `<span class="pc-ask-action-time pc-hint" title="${pcHubEscapeHtml(m.at)}">${pcHubEscapeHtml(pcHubRelativeTime(m.at))}</span>` : ""}
          ${m.jobSuggestion ? `<button type="button" class="pc-ask-action pc-ask-action--run" data-action="run-job" data-idx="${i}" title="Run this as a page job on the active tab">Run on this tab</button>` : ""}
          ${
            m.searchOffer && m.searchOffer.firecrawl && m.searchOffer.firecrawl.enabled
              ? `<button type="button" class="pc-ask-action pc-ask-action--run" data-action="search-offer-firecrawl" data-idx="${i}" title="${pcHubEscapeHtml(m.searchOffer.firecrawl.tip || "")}">${pcHubEscapeHtml(m.searchOffer.firecrawl.label || "Use Firecrawl search?")}</button>`
              : ""
          }
          ${
            m.searchOffer && m.searchOffer.perplexity
              ? m.searchOffer.perplexity.enabled
                ? `<button type="button" class="pc-ask-action pc-ask-action--run" data-action="search-offer-perplexity" data-idx="${i}" title="${pcHubEscapeHtml(m.searchOffer.perplexity.tip || "")}">${pcHubEscapeHtml(m.searchOffer.perplexity.label || "Use Perplexity?")}</button>`
                : `<button type="button" class="pc-ask-action" data-action="search-offer-perplexity-hint" data-idx="${i}" disabled title="${pcHubEscapeHtml(m.searchOffer.perplexity.tip || "Save Perplexity key in Vault")}">${pcHubEscapeHtml(m.searchOffer.perplexity.label || "Use Perplexity?")} (no key)</button>`
              : ""
          }
        </div>
      </div>`;
    })
    .join("");

  el.querySelectorAll("[data-action='run-job']").forEach((btn) => {
    btn.addEventListener("click", () => {
      const msg = pcHubAskMessages[Number(btn.getAttribute("data-idx"))];
      if (!msg || !msg.jobSuggestion || pcHubAskBusy) return;
      const jobText = msg.jobSuggestion;
      msg.jobSuggestion = null; // one run per suggestion
      pcHubRunJobTurn(jobText);
    });
  });

  el.querySelectorAll("[data-action='search-offer-firecrawl'], [data-action='search-offer-perplexity']").forEach(
    (btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.getAttribute("data-idx"));
        const msg = pcHubAskMessages[idx];
        if (!msg || !msg.searchOffer || pcHubAskBusy) return;
        const provider =
          btn.getAttribute("data-action") === "search-offer-perplexity" ? "perplexity" : "firecrawl";
        const q = String((msg.searchOffer && msg.searchOffer.query) || "").trim();
        if (!q) return;
        msg.searchOffer = null;
        renderAskTranscript();
        void pcHubVincentSearchOfferTurn(q, provider);
      });
    }
  );

  el.querySelectorAll("[data-action='copy']").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const idx = Number(btn.getAttribute("data-idx"));
      const msg = pcHubAskMessages[idx];
      if (!msg || msg.role !== "assistant") return;
      const copyText = msg.content || "";
      try {
        await navigator.clipboard.writeText(copyText);
        btn.textContent = "Copied";
        setTimeout(() => {
          btn.textContent = "Copy";
        }, 1200);
      } catch (_) {
        btn.textContent = "Failed";
        setTimeout(() => {
          btn.textContent = "Copy";
        }, 1200);
      }
    });
  });
  pcHubScrollTranscriptToEnd();
  // Draw finished ```mermaid fences (skip pending/streaming — see mermaid-render.js).
  if (typeof pcHubEnhanceMermaid === "function") {
    void pcHubEnhanceMermaid(el);
  }
}

// Composer re-renders (Vault re-check on every Ask/Hub tab switch) must not eat a half-typed message.
function pcHubSwapComposer(body, html) {
  const prev = document.getElementById("qaMessage");
  const draft = prev ? prev.value : "";
  body.innerHTML = html;
  const next = document.getElementById("qaMessage");
  if (next && draft) next.value = draft;
}

function renderQuickAskOffline(message) {
  const body = document.getElementById("quickAskBody");
  pcHubSwapComposer(body, `
    <div class="pc-ask-composer pc-ask-composer--offline">
      <p class="pc-hint pc-ask-offline-msg">${pcHubEscapeHtml(message)}</p>
      ${pcHubComposerAttachMarkup()}
      <textarea id="qaMessage" rows="2" placeholder="/scrape this tab, or Retry Vault for chat…"></textarea>
      <div class="pc-ask-composer-bar">
        <button type="button" id="qaAttachBtn" class="pc-ask-attach-btn" title="Attach PDF or image" aria-label="Attach">+</button>
        <input type="file" id="qaAttachFile" accept="application/pdf,image/png,image/jpeg,image/webp,image/gif" hidden />
        <select id="qaBrowserCtx" class="pc-ask-browser-ctx" title="Browser tab context" aria-label="Browser tab context"></select>
        <select id="qaProvider" disabled aria-label="Provider"><option>—</option></select>
        <button type="button" id="qaRetryVaultBtn" class="pc-btn pc-btn--quiet">Retry Vault</button>
        <button type="button" id="qaAskBtn" class="pc-ask-send" title="Send" aria-label="Send">↑</button>
      </div>
    </div>
  `);
  const retry = document.getElementById("qaRetryVaultBtn");
  if (retry) retry.addEventListener("click", () => refreshVaultStatus());
  wireAskComposerSend({ offline: true });
  wireAskImageAttach();
  pcHubRefreshBrowserTabsUi();
}

/** Pulse the Commands chip while a long hop is active. */
function pcHubSyncCmdChainPulse(on) {
  const btn = document.getElementById("qaCmdBtn");
  if (!btn) return;
  const active = !!on;
  btn.classList.toggle("pc-ask-cmd__btn--chain-pulse", active);
  if (active) btn.setAttribute("aria-busy", "true");
  else btn.removeAttribute("aria-busy");
}

function updateAskPendingStatus(text) {
  const pending = pcHubAskMessages.find((m) => m.pending);
  let chainPulse = false;
  if (pending) {
    pending.content = text || "Working…";
    pending.streaming = false;
    pending.thinking = "";
    chainPulse = /swapping tools|changing skill|resolving gap|stumped —/i.test(
      String(text || "")
    );
    pending.chainPulse = chainPulse;
  }
  pcHubSyncCmdChainPulse(chainPulse);
  // Status swaps (Working… / Thinking…) change structure — full rebuild OK.
  renderAskTranscript();
}

/**
 * Patch the pending assistant turn in-place so stream/typewriter deltas do not
 * rebuild the whole transcript (that flash is what users see as "dump").
 */
function pcHubPatchPendingTurnDom(pending) {
  const root = document.getElementById("qaTranscript");
  if (!root || !pending) return false;
  let turn = root.querySelector(".pc-ask-turn--assistant.pc-ask-turn--pending");
  if (!turn) {
    // First stream tick after empty pending — ensure a pending host exists.
    renderAskTranscript();
    turn = root.querySelector(".pc-ask-turn--assistant.pc-ask-turn--pending");
    if (!turn) return false;
  }

  // Thinking panel: open while streaming; body markdown only.
  let thinkEl = turn.querySelector(".pc-ask-thinking");
  if (pcHubShowThinking && pending.thinking) {
    if (!thinkEl) {
      thinkEl = document.createElement("details");
      thinkEl.className = "pc-ask-thinking";
      thinkEl.open = true;
      thinkEl.innerHTML =
        `<summary>Thinking</summary><div class="pc-ask-thinking-body"></div>`;
      turn.insertBefore(thinkEl, turn.firstChild);
    } else {
      thinkEl.open = true;
    }
    const body = thinkEl.querySelector(".pc-ask-thinking-body");
    if (body) body.innerHTML = pcHubRenderMarkdownSubset(pending.thinking);
  } else if (thinkEl) {
    thinkEl.remove();
  }

  let textEl = turn.querySelector(".pc-ask-assistant-text");
  if (!textEl) {
    textEl = document.createElement("div");
    turn.appendChild(textEl);
  }
  if (pending.streaming) {
    textEl.className = "pc-ask-assistant-text pc-ask-assistant-text--streaming";
    textEl.innerHTML =
      pcHubRenderMarkdownSubset(pending.content || "") +
      `<span class="pc-ask-caret" aria-hidden="true"></span>`;
  } else {
    textEl.className =
      "pc-ask-assistant-text pc-hint pc-ask-pending-pulse" +
      (pending.chainPulse ? " pc-ask-chain-pulse" : "");
    textEl.textContent = pending.content || "Thinking…";
  }
  root.scrollTop = root.scrollHeight;
  return true;
}

/** Live stream/typewriter update on the pending assistant turn (active or parked). */
function updateAskPendingStream(parts, chatId) {
  const id = chatId || pcHubActiveChatId;
  const messages = pcHubMessagesBagFor(id);
  if (!messages) return;
  const pending = messages.find((m) => m.pending);
  if (!pending) return;
  pending.streaming = true;
  pending.thinking = parts && parts.thinking ? pcHubSafeChatText(parts.thinking) : "";
  pending.content = parts && parts.answer ? pcHubSafeChatText(parts.answer) : "";
  if (!pending.content && !pending.thinking) {
    pending.content = "Thinking…";
    pending.streaming = false;
  }
  if (id !== pcHubActiveChatId) {
    const live = pcHubLiveById.get(id);
    if (live) live.messages = messages;
    return;
  }
  if (!pcHubPatchPendingTurnDom(pending)) {
    renderAskTranscript();
    pcHubScrollTranscriptToEnd();
  }
}

/**
 * Prefer Rotator NDJSON stream; fall back to blocking ask + soft typewriter.
 * onPartial({thinking, answer}) updates the pending bubble.
 */
async function pcHubAskWithSmoothReveal(messages, provider, modelId, routeOverride, onPartial) {
  const notify = typeof onPartial === "function" ? onPartial : () => {};
  const useAuto = provider === "__auto__";

  if (useAuto && typeof pcHubRotatorAskStream === "function") {
    const parser =
      typeof pcHubCreateThinkingStreamParser === "function" ? pcHubCreateThinkingStreamParser() : null;
    let thinking = "";
    let answer = "";
    let sawDelta = false;
    const streamed = await pcHubRotatorAskStream(messages, routeOverride || { route_mode: "auto" }, {
      onDelta: (chunk) => {
        const piece = String(chunk || "");
        if (!piece) return;
        sawDelta = true;
        const feed = (slice) => {
          if (!parser) {
            answer += slice;
            notify({ thinking: "", answer });
            return;
          }
          parser.push(slice);
          const snap = parser.snapshot();
          thinking = snap.thinking;
          answer = snap.answer;
          notify({ thinking, answer });
        };
        // Fat buffered chunks → slice so the pending DOM patch paints progressively.
        if (piece.length > 160) {
          let off = 0;
          while (off < piece.length) {
            feed(piece.slice(off, off + 48));
            off += 48;
          }
          return;
        }
        feed(piece);
      },
    });
    if (streamed && streamed.ok) {
      const fin = parser
        ? parser.finish()
        : { thinking: "", answer: streamed.content || "", hadThinking: false };
      // Finalize recovers a fenced paste from thinking when the answer is empty
      // (never re-inject raw think-tag soup).
      const finalized = pcHubFinalizeAssistantReply(
        fin.hadThinking
          ? `<think>${fin.thinking || ""}</think>\n${fin.answer || ""}`
          : fin.answer || streamed.content || ""
      );
      const finalAnswer = finalized.answer;
      // Stream returned one blob with no useful deltas — soft-reveal it.
      if (!sawDelta && (streamed.content || finalAnswer) && typeof pcHubRevealTypewriter === "function") {
        const typed = await pcHubRevealTypewriter(streamed.content || finalAnswer, (p) => notify(p));
        const typedFin = pcHubFinalizeAssistantReply(streamed.content || typed.answer || "");
        return {
          ...streamed,
          content: streamed.content || typedFin.answer,
          _parsedThinking: typedFin.thinking || "",
          _parsedAnswer: typedFin.answer || "",
          _hadThinking: typedFin.hadThinking,
        };
      }
      notify({ thinking: finalized.thinking || "", answer: finalAnswer });
      return {
        ...streamed,
        content: streamed.content || finalized.answer,
        _parsedThinking: finalized.thinking || "",
        _parsedAnswer: finalAnswer,
        _hadThinking: finalized.hadThinking,
      };
    }
    if (streamed && streamed.error === "rotator_locked") return streamed;
    if (streamed && streamed.error && streamed.error !== "stream_unavailable" && streamed.error !== "stream_incomplete") {
      // Hard failure from stream — still try non-stream once for older/partial daemons.
      if (streamed.error !== "stream_unavailable") {
        /* fall through */
      }
    }
  }

  let result;
  if (useAuto && typeof pcHubRotatorAsk === "function") {
    result = await pcHubRotatorAsk(messages, routeOverride || { route_mode: "auto" });
  } else if (typeof pcHubQuickAskAsk === "function") {
    result = await pcHubQuickAskAsk(messages, provider, modelId || null);
  } else {
    return { ok: false, error: "ask_unavailable" };
  }
  if (!result || !result.ok) return result || { ok: false, error: "ask_failed" };

  if (typeof pcHubRevealTypewriter === "function") {
    const fin = await pcHubRevealTypewriter(result.content || "", (p) => notify(p));
    const finalized = pcHubFinalizeAssistantReply(result.content || "");
    notify({ thinking: finalized.thinking, answer: finalized.answer });
    return {
      ...result,
      _parsedThinking: finalized.thinking,
      _parsedAnswer: finalized.answer,
      _hadThinking: finalized.hadThinking,
    };
  }
  const finalized =
    typeof pcHubFinalizeAssistantReply === "function"
      ? pcHubFinalizeAssistantReply(result.content || "")
      : { thinking: "", answer: result.content || "", hadThinking: false };
  notify({ thinking: finalized.thinking, answer: finalized.answer });
  return {
    ...result,
    _parsedThinking: finalized.thinking,
    _parsedAnswer: finalized.answer,
    _hadThinking: finalized.hadThinking,
  };
}

function pcHubFormatAskError(result) {
  const base = (result && result.error) || "Request failed";
  const hint = result && typeof result.hint === "string" ? result.hint.trim() : "";
  const content = result && typeof result.content === "string" ? result.content.trim() : "";
  // Hub-local codes — never let the engine's "other" playbook hide the step log.
  const hubLocal =
    typeof base === "string" &&
    /^(actuate_|skill_|capture_|desk_|ingest_|record_|vault_)/i.test(base);
  if (hubLocal && content && content.length > 8) return content;
  if (hubLocal && hint && hint.length > 8) return hint;

  // Prefer Vault/Hub playbook (rate limit, 404 model, fallback-off, …) over raw HTTP dumps.
  if (typeof pcHubResolveAskPlaybook === "function" && typeof pcHubFormatAskPlaybook === "function") {
    const pb = pcHubResolveAskPlaybook(result || {});
    const body = pcHubFormatAskPlaybook(pb);
    if (body) {
      const log = (result && result.failover_log) || [];
      const tip = Array.isArray(log)
        ? log
            .filter((line) => typeof line === "string" && line.trim())
            .slice(-2)
            .join(" · ")
        : "";
      return tip ? `${body}\n\nDetail: ${tip}` : body;
    }
  }
  // Opaque codes like actuate_step_failed / skill_failed — show the human log instead.
  const opaqueCode = typeof base === "string" && /^[a-z][a-z0-9_]{2,60}$/i.test(base);
  if (opaqueCode && content && content.length > 8) {
    return content;
  }
  if (opaqueCode && hint && hint.length > 8) {
    return hint;
  }
  const log = (result && result.failover_log) || [];
  const parts = [base];
  if (hint) parts.push(hint);
  else if (content && content !== base) parts.push(content);
  if (Array.isArray(log) && log.length) {
    const tip = log
      .filter((line) => typeof line === "string" && line.trim())
      .slice(-4)
      .join(" · ");
    if (tip) parts.push(tip);
  }
  return parts.join("\n\n");
}

/** Dropdown label for Auto after a hop: "Auto · featherless/Qwen…" (value stays __auto__). */
function pcHubFormatAutoOptionLabel(hop) {
  if (!hop || typeof hop !== "object") return "Auto";
  const prov = String(hop.provider || "").trim();
  if (!prov) return "Auto";
  const mid = String(hop.model_id || "").trim();
  let modelBit = mid;
  if (mid.includes("/")) {
    const parts = mid.split("/").filter(Boolean);
    modelBit = parts[parts.length - 1] || mid;
  }
  // Cap length so the narrow Hub select stays readable.
  if (modelBit.length > 28) modelBit = `${modelBit.slice(0, 26)}…`;
  const label = modelBit ? `Auto · ${prov}/${modelBit}` : `Auto · ${prov}`;
  return label.length > 48 ? `${label.slice(0, 46)}…` : label;
}

function pcHubUpdateAutoOptionLabel(hop) {
  const sel = document.getElementById("qaProvider");
  if (!sel) return;
  const opt = Array.from(sel.options || []).find((o) => o.value === "__auto__");
  if (!opt) return;
  if (hop && hop.provider) {
    window.__pcHubLastAutoHop = { provider: hop.provider, model_id: hop.model_id || null };
    opt.textContent = pcHubFormatAutoOptionLabel(window.__pcHubLastAutoHop);
    opt.title = [hop.provider, hop.model_id].filter(Boolean).join(" / ");
  } else {
    window.__pcHubLastAutoHop = null;
    opt.textContent = "Auto";
    opt.title = "Auto";
  }
}

/** Scrub API-key-shaped tokens before anything hits the transcript or history. */
function pcHubSafeChatText(text) {
  if (typeof pcHubRedactSecretsInText === "function") {
    return pcHubRedactSecretsInText(text);
  }
  if (typeof pcHubRedactSecretInText === "function") {
    // Fallback: known single-candidate helper from vault tools (no-op without candidate).
    return String(text == null ? "" : text);
  }
  return String(text == null ? "" : text);
}

/**
 * Detect replies that look cut off mid-thought (unclosed markdown / paren),
 * so we can tell the user it isn't a UI clip — usually the hop stopped early.
 *
 * Do NOT use /\*\*[^*]*$/ — the closing ** of the last bold looks like an opener
 * when later lines use _italic_ (no more asterisks). That false-fired on every
 * feature-scan / trust report and forced a useless "continue".
 */
function pcHubLooksIncompleteReply(text) {
  const t = String(text || "").trim();
  if (t.length < 24) return false;
  // Structured Hub reports are authored complete — never nag.
  if (
    /^##\s+(Features & stack|Aesthetic harvest|Repo trust|Docs vs code|Silent-fail|Vincent toolbox)/m.test(
      t
    )
  ) {
    return false;
  }
  const fences = t.match(/```/g);
  if (fences && fences.length % 2 === 1) return true;
  // Odd count of ** ⇒ a bold span was never closed
  const bolds = t.match(/\*\*/g);
  if (bolds && bolds.length % 2 === 1) return true;
  // Unclosed '(' on the final line only (ignore balanced (observed) mid-report)
  const lastLine = (t.split(/\n/).pop() || "").trim();
  if (/\([^)]*$/.test(lastLine) && /\([^)\n]{8,}$/.test(lastLine)) return true;
  return false;
}

function pcHubWithIncompleteNotice(text, opts) {
  const body = String(text == null ? "" : text);
  if (opts && opts.skipIncompleteCheck) return body;
  if (!pcHubLooksIncompleteReply(body)) return body;
  return (
    body +
    "\n\n_Reply looks cut off (model hop stopped early). Ask Vincent to continue, or pick another hop._"
  );
}

function pcHubPushAskMessage(msg) {
  const out = { ...(msg || {}) };
  if (typeof out.content === "string") out.content = pcHubSafeChatText(out.content);
  if (typeof out.thinking === "string") out.thinking = pcHubSafeChatText(out.thinking);
  if (Array.isArray(out.extras)) {
    out.extras = out.extras.map((x) => (typeof x === "string" ? pcHubSafeChatText(x) : x));
  }
  pcHubAskMessages.push(out);
  return out;
}

function finishAskTurn(result) {
  const gen = result && result._askGen;
  const chatId = (result && result._chatId) || pcHubActiveChatId;
  const at = pcHubIsoNow();
  const isActive = !chatId || chatId === pcHubActiveChatId;

  if (!pcHubAskStillCurrent(chatId, gen)) {
    // Superseded for this thread only — never touch another tab's busy flag.
    if (isActive) {
      const askBtnEarly = document.getElementById("qaAskBtn");
      if (askBtnEarly) askBtnEarly.disabled = false;
      syncAskSendEnabled();
      pcHubSyncCmdChainPulse(false);
    }
    return;
  }

  const buildAssistant = () => {
    if (!result.ok) {
      return {
        role: "assistant",
        content: pcHubFormatAskError(result),
        error: true,
        at,
        upsell: result.upsell || null,
        jobSuggestion: result.jobSuggestion || null,
      };
    }
    const finalized =
      result._hadThinking != null
        ? {
            hadThinking: !!result._hadThinking,
            thinking: result._parsedThinking || "",
            answer:
              result._parsedAnswer != null
                ? String(result._parsedAnswer)
                : pcHubFinalizeAssistantReply(result.content || "").answer,
          }
        : pcHubFinalizeAssistantReply(result.content || "");
    const hop = result.hop && typeof result.hop === "object" ? result.hop : null;
    const answerText =
      finalized.answer || (finalized.hadThinking ? PC_HUB_EMPTY_ANSWER_NOTICE : "(empty response)");
    const finalAnswer = pcHubWithIncompleteNotice(answerText, {
      skipIncompleteCheck: !!(result && result.skipIncompleteCheck),
    });
    if (isActive && result.mode === "auto" && hop) {
      pcHubUpdateAutoOptionLabel(hop);
    }
    return {
      role: "assistant",
      content: finalAnswer,
      thinking: finalized.hadThinking ? finalized.thinking : "",
      at,
      extras: (result.extras || [result.rotator_pitch, result.rotator_nudge].filter(Boolean)).filter(
        Boolean
      ),
      jobSuggestion: result.jobSuggestion || null,
      hop: hop || undefined,
      searchOffer: null,
      _wantSearchOffer:
        typeof pcHubShouldOfferSearchDeepen === "function"
          ? pcHubShouldOfferSearchDeepen({
              ok: !!result.ok,
              fromSearch: !!result.fromSearch,
              offerSearchDeepen: !!result.offerSearchDeepen,
            })
          : !!(result.ok && result.offerSearchDeepen && !result.fromSearch),
      _searchOfferQuery: String(result.searchOfferQuery || "").trim().slice(0, 500),
    };
  };

  if (!isActive) {
    const live = pcHubLiveById.get(chatId);
    if (!live) return;
    live.messages = (live.messages || []).filter((m) => !m.pending);
    const assistant = buildAssistant();
    if (typeof assistant.content === "string") {
      assistant.content = pcHubSafeChatText(assistant.content);
    }
    if (typeof assistant.thinking === "string") {
      assistant.thinking = pcHubSafeChatText(assistant.thinking);
    }
    live.messages.push(assistant);
    live.busy = false;
    if (result.ok) pcHubPersistChatMessages(chatId, live.messages);
    else pcHubRenderOpenTabs();
    return;
  }

  pcHubAskMessages = pcHubAskMessages.filter((m) => !m.pending);
  const assistantMsg = buildAssistant();
  pcHubPushAskMessage(assistantMsg);
  pcHubAskBusy = false;
  pcHubSyncCmdChainPulse(false);
  if (pcHubActiveChatId) pcHubSnapshotActiveToLive();
  const askBtn = document.getElementById("qaAskBtn");
  if (askBtn) askBtn.disabled = false;
  renderAskTranscript();
  syncAskSendEnabled();
  const messageEl = document.getElementById("qaMessage");
  if (messageEl) messageEl.focus();
  if (result.ok) pcHubPersistActiveChat();
  if (assistantMsg._wantSearchOffer && assistantMsg._searchOfferQuery) {
    const offerIdx = pcHubAskMessages.length - 1;
    void pcHubAttachSearchOffer(offerIdx, assistantMsg._searchOfferQuery);
  }
}

/** After a normal LLM completion: attach opt-in Firecrawl / Perplexity chips (click → Vault search). */
async function pcHubAttachSearchOffer(msgIdx, query) {
  const idx = Number(msgIdx);
  const q = String(query || "").trim().slice(0, 500);
  if (!q || idx < 0 || idx >= pcHubAskMessages.length) return;
  let status = {};
  try {
    if (typeof pcHubVincentSearchStatus === "function") {
      status = (await pcHubVincentSearchStatus()) || {};
    }
  } catch (_) {
    status = {};
  }
  const msg = pcHubAskMessages[idx];
  if (!msg || msg.role !== "assistant" || msg.error) return;
  const offer =
    typeof pcHubBuildSearchOffer === "function"
      ? pcHubBuildSearchOffer(q, status)
      : {
          query: q,
          firecrawl: { id: "firecrawl", label: "Use Firecrawl search?", enabled: true, tip: "" },
          perplexity: {
            id: "perplexity",
            label: "Use Perplexity?",
            enabled: !!status.perplexity_configured,
            tip: status.perplexity_hint || "",
          },
        };
  msg.searchOffer = offer;
  delete msg._wantSearchOffer;
  delete msg._searchOfferQuery;
  renderAskTranscript();
  if (pcHubActiveChatId) pcHubSnapshotActiveToLive();
}

// Fire-and-forget: pcHubChatHistoryUpsert never throws (bridge convention),
// so a failed/offline daemon just means this turn stays in-session only.
function pcHubPersistActiveChat() {
  if (!pcHubAskMessages.some((m) => !m.pending && !m.error && String(m.content || "").trim())) {
    return;
  }
  pcHubEnsureActiveChatId();
  pcHubPersistChatMessages(pcHubActiveChatId, pcHubAskMessages);
  pcHubSnapshotActiveToLive();
}

// Loads whichever chat is already active in shared history (set last by
// Vault, PC-Notes, or a prior Hub session) so reopening the panel doesn't
// start blank when there's a real conversation to resume. Runs at most once
// per panel load, and never clobbers a transcript the user already started.
async function pcHubHydrateActiveChat() {
  if (pcHubHistoryHydrated) return;
  pcHubHistoryHydrated = true;
  await pcHubLoadOpenTabs();
  if (pcHubAskMessages.length) {
    pcHubRenderOpenTabs();
    return;
  }
  const list = await pcHubChatHistoryList();
  if (pcHubAskMessages.length) {
    pcHubRenderOpenTabs();
    return;
  }
  // Prefer last open-tab active id if still present.
  const storedActive =
    pcHubOpenTabs.length &&
    (await chrome.storage.local.get(PC_HUB_OPEN_TABS_KEY).then((d) => {
      const b = d && d[PC_HUB_OPEN_TABS_KEY];
      return b && b.activeId;
    }).catch(() => null));
  const activeId = storedActive || (list && list.activeChatId);
  if (!activeId) {
    pcHubRenderOpenTabs();
    return;
  }
  const chat = await pcHubChatHistoryGet(activeId);
  if (pcHubAskMessages.length) {
    pcHubRenderOpenTabs();
    return;
  }
  const messages = pcHubMessagesFromHistoryChat(chat);
  if (!messages.length) {
    pcHubRenderOpenTabs();
    return;
  }
  pcHubActiveChatId = activeId;
  pcHubAskMessages = messages;
  pcHubEnsureOpenTabEntry(activeId, pcHubTitleFromMessages(messages));
  await pcHubPersistOpenTabs();
  pcHubRenderOpenTabs();
  renderAskTranscript();
}

// One-time load of the shared show_thinking pref so the FIRST render of any
// hydrated/existing messages already respects it, not just future toggles.
// If the user flips the checkbox before this fetch resolves,
// pcHubShowThinkingUserSet (set synchronously by the change handler) blocks
// the apply below — an explicit in-session choice always wins over a
// slower-resolving background load, regardless of which started first.
async function pcHubLoadShowThinkingPref() {
  if (pcHubShowThinkingLoaded) return;
  pcHubShowThinkingLoaded = true;
  const prefs = await pcHubChatUiPrefsGet();
  if (pcHubShowThinkingUserSet) return;
  if (!prefs || typeof prefs.show_thinking !== "boolean") return;
  pcHubShowThinking = prefs.show_thinking;
  const toggle = document.getElementById("qaShowThinkingToggle");
  if (toggle) toggle.checked = pcHubShowThinking;
  const tips = document.getElementById("qaUpsellTipsToggle");
  if (tips && prefs.upsell_toasts && typeof prefs.upsell_toasts.enabled === "boolean") {
    tips.checked = prefs.upsell_toasts.enabled;
  }
  renderAskTranscript();
}

// Shared by hydrate-on-load and "open this conversation" — carries thinking
// forward too (history_schema.md preserves unknown message keys).
function pcHubMessagesFromHistoryChat(chat) {
  const raw = chat && Array.isArray(chat.messages) ? chat.messages : [];
  return raw
    .filter((m) => m && (m.role === "user" || m.role === "assistant"))
    .map((m) => {
      const out = {
        role: m.role,
        content: pcHubSafeChatText(String(m.content || "")),
        thinking: typeof m.thinking === "string" ? pcHubSafeChatText(m.thinking) : "",
      };
      if (typeof m.at === "string" && m.at) out.at = m.at;
      return out;
    });
}

// Runs a page job on the active tab as its own assistant turn (the user turn, if any, is already in
// the transcript). Used by slash commands, job chips and the "Run on this tab" suggestion.
async function pcHubRunJobTurn(jobText) {
  if (pcHubAskBusy) return;
  pcHubAskBusy = true;
  const askBtn = document.getElementById("qaAskBtn");
  if (askBtn) askBtn.disabled = true;
  pcHubPushAskMessage({ role: "assistant", content: "Working on this tab…", pending: true });
  renderAskTranscript();
  syncAskSendEnabled();
  if (typeof pcHubRunBrowserJob !== "function") {
    finishAskTurn({ ok: false, error: "Page jobs aren't available in this build." });
    return;
  }
  const job = await pcHubRunBrowserJob(jobText, { onStatus: (s) => updateAskPendingStatus(s) });
  finishAskTurn(job);
}

async function pcHubActiveTabPageUrl() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    return (tab && tab.url) || null;
  } catch (_) {
    return null;
  }
}

async function pcHubOpenVaultTab(tab) {
  if (typeof pcHubShowVault !== "function") return false;
  const res = await pcHubShowVault(tab || "secrets");
  return !!(res && res.ok);
}

async function pcHubVincentSearchTurn(slash, opts) {
  if (pcHubAskBusy) return;
  pcHubAskBusy = true;
  const askBtn = document.getElementById("qaAskBtn");
  if (askBtn) askBtn.disabled = true;
  const q = (slash && slash.query) || "";
  const provider = String((opts && opts.provider) || "auto").trim().toLowerCase() || "auto";
  const label =
    provider === "perplexity"
      ? "Asking Perplexity"
      : provider === "firecrawl"
        ? "Searching (Firecrawl)"
        : "Searching the web";
  pcHubPushAskMessage({
    role: "assistant",
    content: q ? `${label} for “${q.slice(0, 80)}${q.length > 80 ? "…" : ""}”…` : `${label}…`,
    pending: true,
  });
  renderAskTranscript();
  syncAskSendEnabled();
  try {
    if (typeof pcHubVincentSearch !== "function") {
      finishAskTurn({
        ok: false,
        error: "Search module missing — reload the Hub extension.",
        fromSearch: true,
      });
      return;
    }
    const result = await pcHubVincentSearch(q, 8, provider);
    const md =
      (result && result.markdown) ||
      (result && result.ok === false
        ? `No web results (${(result && result.error) || "search_failed"}).`
        : "No web results.");
    // Always show Vault markdown (empty/fenced explained in body); only transport errors fail the turn.
    // fromSearch: do not re-offer deepen chips on search results.
    finishAskTurn({ ok: true, content: md, fromSearch: true, offerSearchDeepen: false });
  } catch (err) {
    finishAskTurn({
      ok: false,
      error: (err && err.message) || String(err) || "search_failed",
      fromSearch: true,
    });
  }
}

/** Post-completion chip click — never fires unless the user confirms. */
async function pcHubVincentSearchOfferTurn(query, provider) {
  const q = String(query || "").trim();
  const prov = String(provider || "").trim().toLowerCase();
  if (!q || (prov !== "firecrawl" && prov !== "perplexity")) return;
  pcHubPushAskMessage({
    role: "user",
    content: prov === "perplexity" ? `Use Perplexity for: ${q}` : `Use Firecrawl search for: ${q}`,
  });
  await pcHubVincentSearchTurn({ command: "search", query: q }, { provider: prov });
}

function pcHubSetAttachBusy(busy, statusText) {
  const spinner = document.getElementById("qaAttachSpinner");
  const meta = document.getElementById("qaImageMeta");
  if (spinner) spinner.hidden = !busy;
  if (busy && meta && statusText) meta.textContent = statusText;
}

function pcHubRefreshImageChip() {
  const chip = document.getElementById("qaImageChip");
  const thumb = document.getElementById("qaImageThumb");
  const icon = document.getElementById("qaAttachIcon");
  const nameEl = document.getElementById("qaAttachName");
  const meta = document.getElementById("qaImageMeta");
  if (!chip) return;
  const img = typeof pcHubGetPendingImage === "function" ? pcHubGetPendingImage() : null;
  const pdf = typeof pcHubGetPendingPdf === "function" ? pcHubGetPendingPdf() : null;
  if (pdf && (pdf.loading || pdf.text != null || (pdf.pages && pdf.pages.length))) {
    chip.hidden = false;
    chip.classList.add("pc-ask-attach-chip");
    if (nameEl) nameEl.textContent = pdf.name || "document.pdf";
    if (icon) {
      icon.hidden = !!(pdf.thumbDataUrl && thumb);
      icon.textContent = "PDF";
    }
    if (thumb) {
      if (pdf.thumbDataUrl) {
        thumb.hidden = false;
        thumb.src = pdf.thumbDataUrl;
        thumb.alt = "PDF preview";
      } else {
        thumb.hidden = true;
        thumb.removeAttribute("src");
      }
    }
    if (meta) {
      if (pdf.loading) {
        meta.textContent = "Reading…";
      } else {
        const pages = pdf.pageCount != null ? `${pdf.pageCount} pages` : "? pages";
        const via = pdf.ocrUsed ? " · OCR" : "";
        const empty = pdf.empty ? " · no text found" : " · ready";
        meta.textContent = `${pages}${via}${empty}`;
      }
    }
    return;
  }
  if (!img || !img.dataUrl) {
    chip.hidden = true;
    if (thumb) {
      thumb.hidden = false;
      thumb.removeAttribute("src");
      thumb.alt = "";
    }
    if (icon) {
      icon.hidden = true;
      icon.textContent = "";
    }
    if (nameEl) nameEl.textContent = "";
    if (meta) meta.textContent = "";
    pcHubSetAttachBusy(false);
    return;
  }
  chip.hidden = false;
  chip.classList.add("pc-ask-attach-chip");
  if (icon) icon.hidden = true;
  if (nameEl) nameEl.textContent = img.name || "Screenshot";
  if (thumb) {
    thumb.hidden = false;
    thumb.src = img.dataUrl;
    thumb.alt = "";
  }
  if (meta) {
    const kb = img.bytes ? Math.round(img.bytes / 1024) : "?";
    meta.textContent = `${img.width || "?"}×${img.height || "?"} · ${kb} KB`;
  }
}

function pcHubComposerAttachMarkup() {
  return `
      <div class="pc-ask-drop-overlay" id="qaDropOverlay" hidden>
        <div class="pc-ask-drop-overlay__label">Drop PDF or image for Vincent</div>
      </div>
      <div id="qaImageChip" class="pc-ask-image-chip pc-ask-attach-chip" hidden>
        <div id="qaAttachIcon" class="pc-ask-attach-chip__icon" hidden>PDF</div>
        <img id="qaImageThumb" class="pc-ask-attach-chip__thumb" alt="" />
        <div class="pc-ask-attach-chip__body">
          <div id="qaAttachName" class="pc-ask-attach-chip__name"></div>
          <span id="qaImageMeta" class="pc-ask-attach-chip__meta"></span>
        </div>
        <span id="qaAttachSpinner" class="pc-ask-spinner" hidden aria-label="Working"></span>
        <button type="button" id="qaImageClear" class="pc-btn pc-btn--quiet" title="Remove attachment">✕</button>
      </div>`;
}

function pcHubClearPendingAttach() {
  if (typeof pcHubClearPendingImage === "function") pcHubClearPendingImage();
  if (typeof pcHubClearPendingPdf === "function") pcHubClearPendingPdf();
}

function pcHubResolveVisionOk(provider, modelId) {
  if (typeof pcHubModelLooksVisionCapable === "function" && pcHubModelLooksVisionCapable(modelId)) {
    return true;
  }
  if (provider === "__auto__") {
    const hops = Array.isArray(window.__pcHubAskProviders) ? window.__pcHubAskProviders : [];
    for (const p of hops) {
      if (typeof pcHubModelLooksVisionCapable === "function" && pcHubModelLooksVisionCapable(p.default_model)) {
        return true;
      }
    }
    if (window.__pcHubLastAutoHop && typeof pcHubModelLooksVisionCapable === "function") {
      return pcHubModelLooksVisionCapable(window.__pcHubLastAutoHop.model_id);
    }
  }
  return false;
}

function wireAskImageAttach() {
  const messageEl = document.getElementById("qaMessage");
  const host = document.querySelector(".pc-ask-composer") || document.getElementById("quickAskBody");
  const clearBtn = document.getElementById("qaImageClear");
  const attachBtn = document.getElementById("qaAttachBtn");
  const fileInput = document.getElementById("qaAttachFile");
  const dropOverlay = document.getElementById("qaDropOverlay");
  if (!messageEl || !host) return;

  function setDropActive(on) {
    host.classList.toggle("pc-ask-composer--drop", !!on);
    if (dropOverlay) dropOverlay.hidden = !on;
  }

  function firstPdfFromList(list) {
    if (!list || list.length == null) return null;
    for (let i = 0; i < list.length; i++) {
      const f = list[i];
      const file =
        f && f.kind === "file" && typeof f.getAsFile === "function" ? f.getAsFile() : f;
      if (file && typeof pcHubIsPdfFile === "function" && pcHubIsPdfFile(file)) return file;
      if (file && (String(file.type || "").toLowerCase() === "application/pdf" || /\.pdf$/i.test(file.name || ""))) {
        return file;
      }
    }
    return null;
  }

  async function takeFiles(list) {
    const pdfFile = firstPdfFromList(list);
    if (pdfFile && typeof pcHubIngestPdfFile === "function") {
      if (typeof pcHubClearPendingImage === "function") pcHubClearPendingImage();
      // Show chip immediately with loading state (Copilot-style).
      if (typeof pcHubSetPendingPdf === "function") {
        pcHubSetPendingPdf({
          name: pdfFile.name || "document.pdf",
          pageCount: null,
          pages: [],
          text: "",
          empty: true,
          loading: true,
        });
      }
      pcHubRefreshImageChip();
      pcHubSetAttachBusy(true, "Reading PDF…");
      syncAskSendEnabled();
      pcHubPushAskMessage({ role: "assistant", content: "Reading PDF…", pending: true });
      renderAskTranscript();
      const res = await pcHubIngestPdfFile(pdfFile, {
        onStatus: (s) => {
          pcHubSetAttachBusy(true, s || "Reading PDF…");
          updateAskPendingStatus(s || "Reading PDF…");
        },
      });
      pcHubAskMessages = pcHubAskMessages.filter((m) => !m.pending);
      pcHubSetAttachBusy(false);
      if (!res.ok) {
        pcHubClearPendingAttach();
        pcHubRefreshImageChip();
        const msg =
          res.error === "pdfjs_unavailable"
            ? "PDF reader not installed in Hub yet — run `pwsh -File scripts/fetch-pdfjs.ps1` in powercore-browser-hub, then reload the extension."
            : res.error === "pdf_too_large"
              ? "PDF is too large (40 MB limit)."
              : `Could not read PDF (${res.error || "failed"}).`;
        pcHubPushAskMessage({ role: "assistant", content: msg, error: true });
        renderAskTranscript();
        syncAskSendEnabled();
        return;
      }
      pcHubRefreshImageChip();
      syncAskSendEnabled();
      if (res.empty) {
        const ocrHint =
          res.ocrError === "ocr_unavailable"
            ? " OCR isn’t available in this build (run `pwsh -File scripts/fetch-tesseract.ps1`, reload Hub)."
            : res.ocrError
              ? ` OCR failed (${res.ocrError}).`
              : " This looks scanned and OCR found nothing.";
        pcHubPushAskMessage({
          role: "assistant",
          content: `Attached **${res.name || "document.pdf"}** (${res.pageCount || "?"} pages) but couldn’t get usable text.${ocrHint} Try another export or paste a section.`,
          error: true,
        });
      } else if (res.ocrUsed) {
        pcHubPushAskMessage({
          role: "assistant",
          content: `Attached **${res.name || "document.pdf"}** (${res.pageCount || "?"} pages) via OCR. Ask me to summarize whenever you’re ready.`,
        });
      }
      renderAskTranscript();
      return;
    }

    if (typeof pcHubIngestClipboardOrFiles !== "function") return;
    pcHubSetAttachBusy(true, "Attaching image…");
    const res = await pcHubIngestClipboardOrFiles(list);
    pcHubSetAttachBusy(false);
    if (!res.ok) {
      if (res.error === "unsupported_type" || res.error === "no_image") return;
      pcHubPushAskMessage({
        role: "assistant",
        content: res.error === "image_too_large" ? "Image is too large after compress — try a smaller screenshot." : `Could not attach image (${res.error || "failed"}).`,
        error: true,
      });
      renderAskTranscript();
      return;
    }
    if (typeof pcHubClearPendingPdf === "function") pcHubClearPendingPdf();
    pcHubRefreshImageChip();
    syncAskSendEnabled();
  }

  if (clearBtn && !clearBtn.dataset.pcWired) {
    clearBtn.dataset.pcWired = "1";
    clearBtn.addEventListener("click", () => {
      pcHubClearPendingAttach();
      pcHubRefreshImageChip();
      syncAskSendEnabled();
    });
  }

  if (attachBtn && fileInput && !attachBtn.dataset.pcWired) {
    attachBtn.dataset.pcWired = "1";
    attachBtn.addEventListener("click", () => fileInput.click());
    fileInput.addEventListener("change", () => {
      const files = fileInput.files;
      if (files && files.length) takeFiles(files);
      fileInput.value = "";
    });
  }

  if (!messageEl.dataset.pcImgPaste) {
    messageEl.dataset.pcImgPaste = "1";
    messageEl.addEventListener("paste", (e) => {
      const items = e.clipboardData && e.clipboardData.items;
      if (!items || !items.length) return;
      let hasImage = false;
      let hasText = false;
      for (let i = 0; i < items.length; i++) {
        const t = items[i].type || "";
        if (t.startsWith("image/")) hasImage = true;
        if (t === "text/plain") hasText = true;
      }
      if (!hasImage) return;
      // Image-only paste: consume clipboard. Image+text: attach image, let text paste normally.
      if (!hasText) e.preventDefault();
      takeFiles(items);
    });
  }

  if (!host.dataset.pcImgDrop) {
    host.dataset.pcImgDrop = "1";
    let dragDepth = 0;
    host.addEventListener("dragenter", (e) => {
      if (!e.dataTransfer || !Array.from(e.dataTransfer.types || []).includes("Files")) return;
      e.preventDefault();
      dragDepth += 1;
      setDropActive(true);
    });
    host.addEventListener("dragleave", () => {
      dragDepth = Math.max(0, dragDepth - 1);
      if (!dragDepth) setDropActive(false);
    });
    host.addEventListener("dragover", (e) => {
      if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files")) {
        e.preventDefault();
        e.dataTransfer.dropEffect = "copy";
        setDropActive(true);
      }
    });
    host.addEventListener("drop", (e) => {
      const files = e.dataTransfer && e.dataTransfer.files;
      dragDepth = 0;
      setDropActive(false);
      if (!files || !files.length) return;
      e.preventDefault();
      takeFiles(files);
    });
  }

  pcHubRefreshImageChip();
}

function wireAskComposerSend(opts) {
  const offline = !!(opts && opts.offline);
  const askBtn = document.getElementById("qaAskBtn");
  const messageEl = document.getElementById("qaMessage");
  if (!askBtn || !messageEl) return;

  async function sendAsk() {
    if (pcHubAskBusy) return;
    const text = messageEl.value.trim();
    const pendingImg = typeof pcHubGetPendingImage === "function" ? pcHubGetPendingImage() : null;
    const pendingPdf = typeof pcHubGetPendingPdf === "function" ? pcHubGetPendingPdf() : null;
    const hasPdf = !!(
      pendingPdf &&
      !pendingPdf.loading &&
      (pendingPdf.text || (pendingPdf.pages && pendingPdf.pages.length))
    );
    if (!text && !(pendingImg && pendingImg.dataUrl) && !hasPdf) return;

    // Routing: chat by default. Page jobs and /search run only on explicit signals.
    // /clear — wipe Ask thread (no Vault; leaves no message residue).
    if (typeof pcHubParseClearSlash === "function" && pcHubParseClearSlash(text)) {
      messageEl.value = "";
      pcHubClearAskThread();
      return;
    }

    // Web search: /search <query> (Vault → Firecrawl or Perplexity when keyed)
    const searchSlash =
      typeof pcHubParseSearchSlash === "function" ? pcHubParseSearchSlash(text) : null;
    if (searchSlash) {
      messageEl.value = "";
      pcHubPushAskMessage({ role: "user", content: pcHubSafeChatText(text) });
      if (offline) {
        pcHubPushAskMessage({
          role: "assistant",
          content: "Vault is offline — `/search` needs the Vault service.",
          error: true,
        });
        renderAskTranscript();
        syncAskSendEnabled();
        return;
      }
      await pcHubVincentSearchTurn(searchSlash);
      return;
    }

    const slash = typeof pcHubParseSlashJob === "function" ? pcHubParseSlashJob(text) : null;
    const chipJob = !slash && pcHubPendingChipJob !== "" && text === pcHubPendingChipJob;
    pcHubPendingChipJob = "";
    if (slash || chipJob) {
      messageEl.value = "";
      pcHubPushAskMessage({ role: "user", content: pcHubSafeChatText(text) });
      await pcHubRunJobTurn(slash ? slash.jobText : text);
      return;
    }
    const jobSuggestion = typeof pcHubJobIntent === "function" && pcHubJobIntent(text) === "suggest" ? text : null;

    if (offline) {
      const offlineImg = typeof pcHubGetPendingImage === "function" ? pcHubGetPendingImage() : null;
      const offlinePdf = typeof pcHubGetPendingPdf === "function" ? pcHubGetPendingPdf() : null;
      pcHubPushAskMessage({
        role: "user",
        content: pcHubSafeChatText(
          text ||
            (offlineImg ? "(image attached)" : "") ||
            (offlinePdf ? `(PDF attached: ${offlinePdf.name || "document.pdf"})` : "")
        ),
        imageThumb: offlineImg && offlineImg.dataUrl ? offlineImg.dataUrl : null,
      });
      pcHubPushAskMessage({
        role: "assistant",
        content: "Vault is offline — chat needs the Vault service. Page scrape/zip still works (try: /scrape offer links pages 1–4).",
        error: true,
        jobSuggestion,
      });
      messageEl.value = "";
      pcHubClearPendingAttach();
      pcHubRefreshImageChip();
      renderAskTranscript();
      syncAskSendEnabled();
      return;
    }

    pcHubEnsureActiveChatId();
    pcHubAskGeneration = (pcHubAskGeneration || 0) + 1;
    const askGen = pcHubAskGeneration;
    const askChatId = pcHubActiveChatId;
    pcHubAskBusy = true;
    askBtn.disabled = true;
    pcHubSnapshotActiveToLive();
    pcHubRenderOpenTabs();

    // PDF path: single excerpt ask, or map→reduce when summarizing a long doc.
    if (hasPdf && pendingPdf) {
      const pdfForTurn = pendingPdf;
      messageEl.value = "";
      pcHubClearPendingAttach();
      pcHubRefreshImageChip();
      pcHubPushAskMessage({
        role: "user",
        content: pcHubSafeChatText(
          text || `Summarize PDF: ${pdfForTurn.name || "document.pdf"} (${pdfForTurn.pageCount || "?"} pages)`
        ),
      });
      pcHubPushAskMessage({ role: "assistant", content: "Reading PDF…", pending: true });
      pcHubSnapshotActiveToLive();
      renderAskTranscript();
      syncAskSendEnabled();

      const providerSelectPdf = document.getElementById("qaProvider");
      const providerPdf =
        providerSelectPdf && !providerSelectPdf.disabled ? providerSelectPdf.value : null;
      const modelIdPdf = window.__pcHubAskCurrentModelId || null;
      const routePdf = {
        route_mode: providerPdf === "__auto__" ? "auto" : "fixed",
      };

      async function askOnce(hist, status) {
        if (status && askChatId === pcHubActiveChatId) updateAskPendingStatus(status);
        return pcHubAskWithSmoothReveal(hist, providerPdf, modelIdPdf, routePdf, (partial) => {
          if (!pcHubAskStillCurrent(askChatId, askGen)) return;
          updateAskPendingStream(partial, askChatId);
        });
      }

      const wantsSum =
        typeof pcHubWantsPdfSummarize === "function"
          ? pcHubWantsPdfSummarize(text, { hasPdf: true })
          : true;
      const pages = Array.isArray(pdfForTurn.pages) ? pdfForTurn.pages : [];
      const chunks =
        typeof pcHubChunkPdfText === "function"
          ? pcHubChunkPdfText(pages)
          : [{ text: pdfForTurn.text || "", fromPage: 1, toPage: pdfForTurn.pageCount || 1 }];
      const mapCap =
        typeof pcHubPdfMaxMapChunks === "number" && pcHubPdfMaxMapChunks > 0
          ? pcHubPdfMaxMapChunks
          : 12;
      const useChunks = chunks.slice(0, mapCap);
      let pdfResult;

      if (!pdfForTurn.text && (!pages.length || pages.every((p) => !String(p.text || "").trim()))) {
        pdfResult = {
          ok: false,
          error:
            "No extractable text in this PDF (scanned/image-only). Paste a section or use a text PDF.",
        };
      } else if (wantsSum && useChunks.length > 1) {
        const sectionSummaries = [];
        let failed = null;
        for (let i = 0; i < useChunks.length; i++) {
          const c = useChunks[i];
          const prompt =
            typeof pcHubBuildPdfMapPrompt === "function"
              ? pcHubBuildPdfMapPrompt({
                  name: pdfForTurn.name,
                  fromPage: c.fromPage,
                  toPage: c.toPage,
                  chunkIndex: i,
                  chunkTotal: useChunks.length,
                  text: c.text,
                })
              : c.text;
          const r = await askOnce(
            [{ role: "user", content: prompt }],
            `Summarizing pages ${c.fromPage}–${c.toPage} (${i + 1}/${useChunks.length})…`
          );
          if (!pcHubAskStillCurrent(askChatId, askGen)) return;
          if (!r.ok) {
            failed = r;
            break;
          }
          sectionSummaries.push(r.content || "");
        }
        if (failed) {
          pdfResult = failed;
        } else {
          const reducePrompt =
            typeof pcHubBuildPdfReducePrompt === "function"
              ? pcHubBuildPdfReducePrompt({
                  name: pdfForTurn.name,
                  pageCount: pdfForTurn.pageCount,
                  sectionSummaries,
                })
              : sectionSummaries.join("\n\n");
          pdfResult = await askOnce(
            [{ role: "user", content: reducePrompt }],
            "Writing overall summary…"
          );
        }
      } else {
        const apiContent =
          typeof pcHubBuildAskUserContentFromPdf === "function"
            ? pcHubBuildAskUserContentFromPdf({ text, pdf: pdfForTurn })
            : `${text}\n\n${(pdfForTurn.text || "").slice(0, 12000)}`;
        pdfResult = await askOnce([{ role: "user", content: apiContent }], "Thinking…");
      }

      if (!pcHubAskStillCurrent(askChatId, askGen)) return;
      finishAskTurn({
        ok: pdfResult.ok,
        content: pdfResult.content,
        error: pdfResult.error,
        hint: pdfResult.hint || null,
        playbook: pdfResult.playbook || null,
        upsell: pdfResult.upsell,
        extras: [pdfResult.rotator_pitch, pdfResult.rotator_nudge].filter(Boolean),
        jobSuggestion,
        hop: pdfResult.hop || null,
        mode: pdfResult.mode || (providerPdf === "__auto__" ? "auto" : "fixed"),
        failover_log: pdfResult.failover_log || null,
        _askGen: askGen,
        _chatId: askChatId,
        _parsedThinking: pdfResult._parsedThinking,
        _parsedAnswer: pdfResult._parsedAnswer,
        _hadThinking: pdfResult._hadThinking,
      });
      return;
    }

    let ocrText = "";
    const imageForTurn = pendingImg && pendingImg.dataUrl ? pendingImg : null;
    if (imageForTurn && typeof pcHubOcrImage === "function") {
      pcHubPushAskMessage({ role: "assistant", content: "Reading image…", pending: true });
      renderAskTranscript();
      const ocr = await pcHubOcrImage(imageForTurn.dataUrl);
      pcHubAskMessages = pcHubAskMessages.filter((m) => !m.pending);
      if (ocr && ocr.ok && ocr.text) {
        ocrText = ocr.text;
        if (typeof pcHubSetPendingOcrText === "function") pcHubSetPendingOcrText(ocrText);
      }
    }

    const providerSelect = document.getElementById("qaProvider");
    const provider = providerSelect && !providerSelect.disabled ? providerSelect.value : null;
    const modelId = window.__pcHubAskCurrentModelId || null;
    const visionOk = !!(imageForTurn && pcHubResolveVisionOk(provider, modelId));
    const apiContent =
      typeof pcHubBuildAskUserContent === "function"
        ? pcHubBuildAskUserContent({
            text,
            image: imageForTurn,
            ocrText,
            visionOk,
          })
        : text;
    const displayText = pcHubSafeChatText(
      typeof apiContent === "string"
        ? apiContent
        : Array.isArray(apiContent)
          ? String((apiContent.find((p) => p && p.type === "text") || {}).text || text || "(image)")
          : text || "(image)"
    );

    messageEl.value = "";
    let thumbTiny = null;
    if (imageForTurn && typeof pcHubMakeTinyThumbDataUrl === "function") {
      thumbTiny = await pcHubMakeTinyThumbDataUrl(imageForTurn.dataUrl, 96);
    }
    if (typeof pcHubClearPendingImage === "function") pcHubClearPendingImage();
    pcHubRefreshImageChip();

    pcHubPushAskMessage({
      role: "user",
      content: displayText,
      imageThumb: thumbTiny || null,
    });
    pcHubPushAskMessage({ role: "assistant", content: "", pending: true });
    renderAskTranscript();
    syncAskSendEnabled();

    const baseHistory = pcHubAskMessages
      .filter((m) => !m.pending && !m.error)
      .map((m, idx, arr) => {
        const isLastUser = m.role === "user" && idx === arr.length - 1;
        if (isLastUser && apiContent != null) {
          return { role: "user", content: apiContent };
        }
        return { role: m.role, content: pcHubSafeChatText(m.content) };
      });
    // Hub knows the open tab — attach URL/title always; page text when the ask
    // is about "this page/tab" (so "summarize this page" stops asking for a link).
    // Explicit strip/dropdown attach (All or selected tabs) overrides header focus.
    let history = baseHistory;
    let pageContextBlob = null;
    if (
      !imageForTurn &&
      typeof pcHubCaptureActivePageContext === "function" &&
      typeof pcHubAttachPageContextToAskMessages === "function"
    ) {
      const attachMode = pcHubBrowserAttachMode || "header";
      const focusMode = pcHubTabFocusMode || "current";
      let effectiveFocus = focusMode;
      if (attachMode === "none") effectiveFocus = "none";
      else if (attachMode === "all") effectiveFocus = "all";
      else if (attachMode === "tabs" && pcHubBrowserAttachIds.size > 0) effectiveFocus = "tabs";
      // attachMode === "header" → keep header focusMode
      if (effectiveFocus !== "none") {
        const withText =
          typeof pcHubWantsPageContext === "function" ? pcHubWantsPageContext(text) : false;
        if (withText) {
          updateAskPendingStatus(
            effectiveFocus === "all"
              ? "Reading open tabs…"
              : effectiveFocus === "tabs"
                ? "Reading attached tabs…"
                : "Reading this page…"
          );
        }
        let capture = pcHubCaptureActivePageContext;
        let captureArg = { withText };
        if (effectiveFocus === "all" && typeof pcHubCaptureAllTabsContext === "function") {
          capture = pcHubCaptureAllTabsContext;
        } else if (effectiveFocus === "tabs" && typeof pcHubCaptureTabsByIds === "function") {
          capture = pcHubCaptureTabsByIds;
          captureArg = [[...pcHubBrowserAttachIds], { withText }];
        }
        const ctx =
          effectiveFocus === "tabs"
            ? await capture(captureArg[0], captureArg[1])
            : await capture(captureArg);
        if (ctx && ctx.ok) {
          const ctxForGate = {
            ...ctx,
            withTextRequested: withText,
            focusMode: effectiveFocus,
          };
          // Host gate: page deixis + empty extract → /scrape chip, no model deliverable.
          if (
            withText &&
            typeof pcHubPageBlindRecoveryNeeded === "function" &&
            pcHubPageBlindRecoveryNeeded(ctxForGate, text)
          ) {
            const chips =
              typeof pcHubPageBlindRecoveryChips === "function"
                ? pcHubPageBlindRecoveryChips(ctx)
                : [
                    {
                      id: "page-blind-scrape",
                      label: "Scrape this tab",
                      fill: "/scrape",
                      tip: "List this page's links",
                      policy: "propose_invoke",
                    },
                  ];
            const msg =
              typeof pcHubPageBlindRecoveryMessage === "function"
                ? pcHubPageBlindRecoveryMessage(ctx)
                : "I can't read this tab's text. Run /scrape, then ask again.";
            finishAskTurn({
              ok: true,
              content: msg,
              skipIncompleteCheck: true,
              _askGen: askGen,
              _chatId: askChatId,
            });
            return;
          }
          history = pcHubAttachPageContextToAskMessages(baseHistory, ctxForGate);
          if (
            withText &&
            (effectiveFocus === "all" || effectiveFocus === "tabs") &&
            ctx.coverageSummary &&
            askChatId === pcHubActiveChatId
          ) {
            updateAskPendingStatus(ctx.coverageSummary);
          }
          // Messages carry full multi-tab bodies; blob is risk/routing hint only.
          const blobBodyCap =
            effectiveFocus === "all" || effectiveFocus === "tabs" ? 24000 : 4000;
          pageContextBlob = pcHubSafeChatText(
            [
              ctx.coverageSummary || "",
              ctx.pageUrl || ctx.url,
              ctx.pageTitle || ctx.title,
              ctx.coverageLedger || ctx.allTabsList || "",
              withText ? (ctx.text || "").slice(0, blobBodyCap) : "",
            ]
              .filter(Boolean)
              .join("\n")
          );
        }
      }
    }

    async function runAsk(hist, useVision) {
      let h = hist;
      if (!useVision && imageForTurn && typeof pcHubBuildAskUserContent === "function") {
        const textFallback = pcHubBuildAskUserContent({
          text,
          image: imageForTurn,
          ocrText,
          visionOk: false,
        });
        h = hist.map((m, i) =>
          i === hist.length - 1 && m.role === "user" ? { role: "user", content: textFallback } : m
        );
      }
      if (askChatId === pcHubActiveChatId) updateAskPendingStatus("Thinking…");
      let result = await pcHubAskWithSmoothReveal(
        h,
        provider,
        modelId,
        { route_mode: provider === "__auto__" ? "auto" : "fixed", page_context: pageContextBlob || undefined },
        (partial) => {
          if (!pcHubAskStillCurrent(askChatId, askGen)) return;
          updateAskPendingStream(partial, askChatId);
        }
      );
      if (!result.ok && (result.error === "rotator_locked" || result.upsell) && providerSelect && provider === "__auto__") {
        const fixedOpt = Array.from(providerSelect.options || []).find((o) => o.value && o.value !== "__auto__");
        if (fixedOpt) {
          result = await pcHubAskWithSmoothReveal(h, fixedOpt.value, null, null, (partial) => {
            if (!pcHubAskStillCurrent(askChatId, askGen)) return;
            updateAskPendingStream(partial, askChatId);
          });
          if (result.ok) {
            result.rotator_nudge = result.rotator_nudge || "Auto needs Rotator — used your first key instead.";
          }
        }
      }
      return result;
    }

    let result = await runAsk(history, visionOk);
    // Vision hop rejected image → one text+OCR retry.
    if (
      !result.ok &&
      visionOk &&
      imageForTurn &&
      /image|vision|multimodal|unsupported|invalid/i.test(String(result.error || "") + (result.failover_log || []).join(" "))
    ) {
      if (askChatId === pcHubActiveChatId) {
        updateAskPendingStatus("Retrying without vision (OCR text only)…");
      }
      result = await runAsk(history, false);
    }
    finishAskTurn({
      ok: result.ok,
      content: result.content,
      error: result.error,
      hint: result.hint || null,
      playbook: result.playbook || null,
      upsell: result.upsell,
      extras: [result.rotator_pitch, result.rotator_nudge].filter(Boolean),
      jobSuggestion,
      hop: result.hop || null,
      mode: result.mode || (provider === "__auto__" ? "auto" : "fixed"),
      failover_log: result.failover_log || null,
      _askGen: askGen,
      _chatId: askChatId,
      _parsedThinking: result._parsedThinking,
      _parsedAnswer: result._parsedAnswer,
      _hadThinking: result._hadThinking,
      // Opt-in deepen only after first LLM completion — never auto-call search APIs here.
      offerSearchDeepen: !!result.ok,
      searchOfferQuery: text,
      fromSearch: false,
    });
  }

  askBtn.onclick = sendAsk;
  messageEl.onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendAsk();
    }
  };
  messageEl.oninput = syncAskSendEnabled;
  syncAskSendEnabled();
}

function renderQuickAskComposer(providers, seed) {
  const body = document.getElementById("quickAskBody");
  if (!providers.length) {
    renderQuickAskOffline("No Vault LLM keys with an OpenAI-compatible provider found yet — add one in Vault, then Refresh on Hub. Page scrape/zip still works from the box below.");
    return;
  }

  const providerOptions = providers
    .map((p) => `<option value="${pcHubEscapeHtml(p.provider)}">${pcHubEscapeHtml(p.provider)}</option>`)
    .join("");
  const autoLabel = pcHubFormatAutoOptionLabel(window.__pcHubLastAutoHop || null);
  const options = `<option value="__auto__">${pcHubEscapeHtml(autoLabel)}</option>${providerOptions}`;
  pcHubSwapComposer(body, `
    <div class="pc-ask-composer">
      ${pcHubComposerAttachMarkup()}
      <textarea id="qaMessage" rows="2" placeholder="Ask Vincent… (paste or drop a screenshot or PDF)"></textarea>
      <div class="pc-ask-composer-bar">
        <button type="button" id="qaAttachBtn" class="pc-ask-attach-btn" title="Attach PDF or image" aria-label="Attach">+</button>
        <input type="file" id="qaAttachFile" accept="application/pdf,image/png,image/jpeg,image/webp,image/gif" hidden />
        <div class="pc-ask-cmd" id="qaCmdWrap">
          <button type="button" id="qaCmdBtn" class="pc-ask-cmd__btn" aria-haspopup="menu" aria-expanded="false" title="Commands">Commands ▴</button>
          <div id="qaCmdMenu" class="pc-ask-cmd__menu" role="menu" hidden></div>
        </div>
        <select id="qaBrowserCtx" class="pc-ask-browser-ctx" title="Browser tab context" aria-label="Browser tab context"></select>
        <select id="qaProvider" title="Provider">${options}</select>
        <button type="button" id="qaAskBtn" class="pc-ask-send" title="Send" aria-label="Send">↑</button>
      </div>
    </div>
  `);
  window.__pcHubAskProviders = providers;
  pcHubWireCommandsMenu({ prefsWritable: pcHubPrefsWritable });
  wireAskImageAttach();
  pcHubRefreshBrowserTabsUi();

  const providerSelect = document.getElementById("qaProvider");
  if (seed && seed.auto) {
    providerSelect.value = "__auto__";
    if (window.__pcHubLastAutoHop) pcHubUpdateAutoOptionLabel(window.__pcHubLastAutoHop);
  } else if (seed && providers.some((p) => p.provider === seed.provider)) {
    providerSelect.value = seed.provider;
  }

  window.__pcHubAskCurrentModelId =
    seed && !seed.auto && providerSelect.value === seed.provider && seed.modelId
      ? seed.modelId
      : null;

  async function persistRouteFromSelect() {
    if (!pcHubPrefsWritable || typeof pcHubRoutePrefsPatch !== "function") return;
    const patch = pcHubRoutePrefsPatch(providerSelect.value);
    if (providerSelect.value !== "__auto__") {
      patch.fixed_model_id = window.__pcHubAskCurrentModelId;
    }
    await pcHubQuickAskPrefsPut(patch);
  }

  providerSelect.addEventListener("change", () => {
    if (providerSelect.value === "__auto__") {
      window.__pcHubAskCurrentModelId = null;
      // Keep last hop label if we have one; otherwise plain Auto.
      pcHubUpdateAutoOptionLabel(window.__pcHubLastAutoHop || null);
    } else {
      const chosen = providers.find((p) => p.provider === providerSelect.value);
      window.__pcHubAskCurrentModelId = (chosen && chosen.default_model) || null;
    }
    persistRouteFromSelect();
  });

  wireAskComposerSend({ offline: false });
}

/** Upward Commands menu: browser + Vault shortcuts — keeps the composer bar minimal. */
function pcHubWireCommandsMenu(opts) {
  const btn = document.getElementById("qaCmdBtn");
  const menu = document.getElementById("qaCmdMenu");
  if (!btn || !menu) return;
  const prefsWritable = !!(opts && opts.prefsWritable);

  function cmdItemHtml(it) {
    const tip = pcHubEscapeHtml(it.tip || it.label || "");
    return `<button type="button" class="pc-ask-cmd__item" role="menuitem" title="${tip}" aria-label="${tip}" data-cmd-id="${pcHubEscapeHtml(it.id)}" data-fill="${pcHubEscapeHtml(it.fill || "")}" data-run="${pcHubEscapeHtml(it.run || "")}">${pcHubEscapeHtml(it.label)}</button>`;
  }

  function closeMenu() {
    menu.hidden = true;
    btn.setAttribute("aria-expanded", "false");
  }

  function openMenu() {
    menu.hidden = false;
    btn.setAttribute("aria-expanded", "true");
  }

  function fillMenu() {
    const groups = [
      {
        title: "Browser",
        items: [
          {
            id: "search",
            label: "Search the web…",
            tip: "`/search` via Vault (needs a FIRECRAWL_API_KEY or PERPLEXITY_API_KEY in Vault).",
            fill: "/search ",
          },
          { id: "scrape", label: "List page links", tip: "List links on this page (all hosts).", fill: "/scrape" },
          {
            id: "scrape-gh",
            label: "Scrape GitHub links",
            tip: "List GitHub links found on this page.",
            fill: "/scrape github links",
          },
        ],
      },
    ];
    const vaultItems = [{ id: "vault", label: "Open Vault", tip: "Raise the Vault window.", run: "vault" }];
    if (prefsWritable) {
      vaultItems.push({
        id: "set-default",
        label: "Set route as default",
        tip: "Save the current Vincent route (Auto or fixed provider) as the default.",
        run: "set-default",
      });
    }
    groups.push({ title: "Vault", items: vaultItems });
    menu.innerHTML = groups
      .map((g) => `<div class="pc-ask-cmd__group">${pcHubEscapeHtml(g.title)}</div>${g.items.map(cmdItemHtml).join("")}`)
      .join("");
  }

  btn.onclick = (e) => {
    e.stopPropagation();
    if (!menu.hidden) {
      closeMenu();
      return;
    }
    fillMenu();
    openMenu();
  };

  menu.onclick = async (e) => {
    const el = e.target && e.target.closest ? e.target.closest("[data-cmd-id]") : null;
    if (!el) return;
    e.preventDefault();
    closeMenu();
    const run = el.getAttribute("data-run") || "";
    const fill = el.getAttribute("data-fill") || "";
    const messageEl = document.getElementById("qaMessage");

    if (run === "vault") {
      await pcHubOpenVaultTab("secrets");
      return;
    }
    if (run === "set-default") {
      const providerSelect = document.getElementById("qaProvider");
      if (!providerSelect || typeof pcHubQuickAskPrefsPut !== "function") return;
      const patch =
        typeof pcHubRoutePrefsPatch === "function"
          ? pcHubRoutePrefsPatch(providerSelect.value)
          : {
              route_mode: providerSelect.value === "__auto__" ? "auto" : "fixed",
              fixed_provider: providerSelect.value === "__auto__" ? null : providerSelect.value,
            };
      if (providerSelect.value !== "__auto__") {
        patch.fixed_model_id = window.__pcHubAskCurrentModelId;
      }
      await pcHubQuickAskPrefsPut(patch);
      return;
    }
    if (fill && messageEl) {
      messageEl.value = fill;
      messageEl.focus();
      syncAskSendEnabled();
    }
  };

  document.addEventListener(
    "click",
    (e) => {
      const wrap = document.getElementById("qaCmdWrap");
      if (!wrap || menu.hidden) return;
      if (!wrap.contains(e.target)) closeMenu();
    },
    true
  );
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !menu.hidden) closeMenu();
  });
}

function syncAskSendEnabled() {
  const askBtn = document.getElementById("qaAskBtn");
  const messageEl = document.getElementById("qaMessage");
  if (!askBtn || !messageEl) return;
  const hasImg =
    typeof pcHubGetPendingImage === "function" &&
    pcHubGetPendingImage() &&
    pcHubGetPendingImage().dataUrl;
  const pdf = typeof pcHubGetPendingPdf === "function" ? pcHubGetPendingPdf() : null;
  const hasPdf = !!(
    pdf &&
    !pdf.loading &&
    !pdf.empty &&
    (pdf.text || (pdf.pages && pdf.pages.length))
  );
  const attachBusy = !!(pdf && pdf.loading);
  askBtn.classList.toggle(
    "pc-ask-send--ready",
    (!!messageEl.value.trim() || !!hasImg || !!hasPdf) && !pcHubAskBusy && !attachBusy
  );
}

// --- Previous conversations (I3) — paginated list in the settings panel,
// row actions mirror Vault's Chats rail (archive/restore, export, delete),
// bridged over the same /v1/chat/history/* routes Phase 2 added. -----------

const PC_HUB_CONV_PAGE_SIZE = 25;
let pcHubConvChats = []; // flat, bucket-tagged, in list order (buckets, then archived)
let pcHubConvPage = 0;
let pcHubConvLoading = false;

function pcHubConvBucketLabel(id) {
  return (
    { today: "Today", yesterday: "Yesterday", last7: "Previous 7 days", last30: "Previous 30 days", older: "Older" }[id] || id
  );
}

function pcHubRelativeTime(iso) {
  const t = Date.parse(iso || "");
  if (!Number.isFinite(t)) return "";
  const diffMs = Date.now() - t;
  const mins = Math.floor(diffMs / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  try {
    return new Date(t).toLocaleDateString();
  } catch (_) {
    return "";
  }
}

function pcHubFlattenConvChats(data) {
  const out = [];
  ((data && data.buckets) || []).forEach((b) => {
    (b.chats || []).forEach((c) => out.push({ ...c, bucketLabel: pcHubConvBucketLabel(b.id) }));
  });
  const archived = (data && data.archived) || [];
  if (archived.length) {
    archived.forEach((c) => out.push({ ...c, bucketLabel: "Archived" }));
  }
  return out;
}

async function pcHubLoadConversations() {
  if (pcHubConvLoading) return;
  pcHubConvLoading = true;
  const list = document.getElementById("qaConvList");
  if (list && !pcHubConvChats.length) list.innerHTML = `<p class="pc-ask-conv-empty">Loading…</p>`;
  const searchEl = document.getElementById("qaConvSearch");
  const q = searchEl ? String(searchEl.value || "").trim() : "";
  if (q && typeof pcHubChatHistorySearch === "function") {
    const hits = await pcHubChatHistorySearch(q, 50);
    pcHubConvLoading = false;
    pcHubConvChats = (hits || []).map((c) => ({
      ...c,
      bucketLabel: c.archived ? "Archived" : "Matches",
    }));
    pcHubConvPage = 0;
    pcHubRenderConversations();
    return;
  }
  const data = await pcHubChatHistoryList();
  pcHubConvLoading = false;
  if (!data) {
    if (list) list.innerHTML = `<p class="pc-ask-conv-empty">Could not load — is Vault running?</p>`;
    const pager = document.getElementById("qaConvPager");
    if (pager) pager.hidden = true;
    return;
  }
  pcHubConvChats = pcHubFlattenConvChats(data);
  pcHubRenderConversations();
}

function pcHubRenderConversations() {
  const list = document.getElementById("qaConvList");
  const pager = document.getElementById("qaConvPager");
  if (!list) return;
  if (!pcHubConvChats.length) {
    const searchEl = document.getElementById("qaConvSearch");
    const q = searchEl ? String(searchEl.value || "").trim() : "";
    list.innerHTML = q
      ? `<p class="pc-ask-conv-empty">No chats match “${pcHubEscapeHtml(q)}”.</p>`
      : `<p class="pc-ask-conv-empty">No conversations yet.</p>`;
    if (pager) pager.hidden = true;
    return;
  }
  const totalPages = Math.max(1, Math.ceil(pcHubConvChats.length / PC_HUB_CONV_PAGE_SIZE));
  pcHubConvPage = Math.min(Math.max(0, pcHubConvPage), totalPages - 1);
  const start = pcHubConvPage * PC_HUB_CONV_PAGE_SIZE;
  const slice = pcHubConvChats.slice(start, start + PC_HUB_CONV_PAGE_SIZE);

  let html = "";
  let lastLabel = null;
  slice.forEach((chat) => {
    if (chat.bucketLabel !== lastLabel) {
      html += `<p class="pc-ask-conv-bucket-label">${pcHubEscapeHtml(chat.bucketLabel)}</p>`;
      lastLabel = chat.bucketLabel;
    }
    const id = pcHubEscapeHtml(chat.id);
    const archived = !!chat.archived;
    const archiveIcon = archived ? "↑" : "⬇";
    const archiveTitle = archived ? "Restore" : "Archive";
    const snippet = chat.snippet
      ? `<span class="pc-ask-conv-snippet pc-hint">${pcHubEscapeHtml(String(chat.snippet).slice(0, 120))}</span>`
      : "";
    html += `
      <div class="pc-ask-conv-row">
        <button type="button" class="pc-ask-conv-open" data-id="${id}">
          <span class="pc-ask-conv-title">${pcHubEscapeHtml(chat.title || "New chat")}</span>
          ${snippet}
          <span class="pc-ask-conv-meta pc-hint">${pcHubEscapeHtml(pcHubRelativeTime(chat.updatedAt))} · ${Number(chat.messageCount) || 0} msg</span>
        </button>
        <div class="pc-ask-conv-actions">
          <button type="button" class="pc-icon-btn" data-action="archive" data-id="${id}" data-archived="${archived ? "1" : "0"}" title="${archiveTitle}" aria-label="${archiveTitle}">${archiveIcon}</button>
          <button type="button" class="pc-ask-action pc-ask-conv-export" data-action="export" data-id="${id}" title="Export markdown including Thinking (Save As)">Export</button>
          <button type="button" class="pc-icon-btn pc-icon-btn--danger" data-action="delete" data-id="${id}" title="Delete" aria-label="Delete">×</button>
        </div>
      </div>`;
  });
  list.innerHTML = html;

  list.querySelectorAll(".pc-ask-conv-open").forEach((btn) => {
    btn.addEventListener("click", () => pcHubOpenConversation(btn.getAttribute("data-id")));
  });
  list.querySelectorAll("[data-action='archive']").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const id = btn.getAttribute("data-id");
      const wasArchived = btn.getAttribute("data-archived") === "1";
      btn.disabled = true;
      await pcHubChatHistoryArchive(id, !wasArchived);
      pcHubLoadConversations();
    });
  });
  list.querySelectorAll("[data-action='export']").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const row = btn.closest(".pc-ask-conv-row");
      const titleEl = row && row.querySelector(".pc-ask-conv-title");
      const railTitle = (titleEl && titleEl.textContent) || "";
      pcHubExportConversation(btn.getAttribute("data-id"), railTitle);
    });
  });
  list.querySelectorAll("[data-action='delete']").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const id = btn.getAttribute("data-id");
      const row = btn.closest(".pc-ask-conv-row");
      const titleEl = row && row.querySelector(".pc-ask-conv-title");
      const title = (titleEl && titleEl.textContent) || "this chat";
      if (!confirm(`Delete "${title}"? This cannot be undone.`)) return;
      btn.disabled = true;
      const ok = await pcHubChatHistoryDelete(id);
      if (ok && pcHubActiveChatId === id) {
        // Deleting the chat behind the settings panel must not leave stale
        // messages visible once the panel closes.
        pcHubActiveChatId = null;
        pcHubAskMessages = [];
        pcHubResetEmptyStateChips();
        renderAskTranscript();
      }
      pcHubLoadConversations();
    });
  });

  if (pager) {
    pager.hidden = totalPages <= 1;
    const info = document.getElementById("qaConvPageInfo");
    if (info) info.textContent = `${pcHubConvPage + 1} / ${totalPages}`;
    const prevBtn = document.getElementById("qaConvPrevBtn");
    const nextBtn = document.getElementById("qaConvNextBtn");
    if (prevBtn) prevBtn.disabled = pcHubConvPage <= 0;
    if (nextBtn) nextBtn.disabled = pcHubConvPage >= totalPages - 1;
  }
}

async function pcHubOpenConversation(id) {
  if (!id) return;
  // Same park+switch path as the tab strip — keeps in-flight completions alive.
  if (pcHubActiveChatId === id) {
    closeAskSettings();
    return;
  }
  await pcHubSwitchOpenTab(id);
  closeAskSettings();
}

// I4: there's no documented shared "PC-Notes folder" today — PC-Notes is a
// local markdown editor the user points at whatever folder they like (like
// an Obsidian vault), not a fixed, discoverable path the daemon could target
// directly. Save As lets the user drop the export straight into
// whichever folder PC-Notes already watches — same posture as Vault's own
// chat export (Tk's Save As dialog in rotator_panes.py).
//
// Chrome quirk: chrome.downloads.download({ url: blob:… }) often ignores
// `filename` and names the file after the blob UUID (screenshot: a904b5e9-….md).
// Prefer showSaveFilePicker for Save As; for auto-route use data: URLs.
async function pcHubSaveBlobAs(blob, filename, types) {
  // Markdown blobs never fall back to bare `download`/`chat`/UUID: the shared
  // builder always supplies {title}__{id}_{ts}.md (title "chat" only here).
  const isMarkdown = /markdown/i.test((blob && blob.type) || "") || /\.md$/i.test(String(filename || ""));
  const mdFallback = () =>
    typeof pcHubExportLeaf === "function" ? pcHubExportLeaf({}) : `chat__0_${Date.now()}.md`;
  let name = String(filename || "")
    .replace(/[\\/:*?"<>|]+/g, "-")
    .replace(/\s+/g, " ")
    .trim();
  if (!name) name = isMarkdown ? mdFallback() : "download";
  if (
    isMarkdown &&
    ((typeof pcHubLooksLikeUuidStem === "function" && pcHubLooksLikeUuidStem(name)) ||
      /^download(\.md)?$/i.test(name))
  ) {
    name = mdFallback();
  }
  if (typeof window.showSaveFilePicker === "function") {
    try {
      const handle = await window.showSaveFilePicker({
        suggestedName: name,
        types: types || [
          {
            description: "Markdown",
            accept: { "text/markdown": [".md"], "text/plain": [".txt"] },
          },
        ],
      });
      const writable = await handle.createWritable();
      await writable.write(blob);
      await writable.close();
      return true;
    } catch (err) {
      // User cancelled — stop. Other errors fall through to downloads API.
      if (err && (err.name === "AbortError" || err.name === "NotAllowedError")) {
        return false;
      }
    }
  }
  // Fallback: Downloads-relative path. Use data: URL so `filename` sticks.
  const settings =
    typeof pcHubGetSettings === "function" ? await pcHubGetSettings() : {};
  const routed =
    typeof pcHubRoutedPath === "function"
      ? pcHubRoutedPath(name, settings.downloadFolder || "PowerCore Hub")
      : name;
  let packed;
  if (typeof pcHubDownloadUrlForBlob === "function") {
    packed = await pcHubDownloadUrlForBlob(blob);
  } else {
    const blobUrl = URL.createObjectURL(blob);
    packed = { url: blobUrl, revoke: () => URL.revokeObjectURL(blobUrl) };
  }
  try {
    const downloadId = await chrome.downloads.download({
      url: packed.url,
      filename: routed,
      saveAs: false,
      conflictAction: "uniquify",
    });
    if (packed.revoke) pcHubRevokeWhenDone(downloadId, packed.url);
    return true;
  } catch (_) {
    if (packed.revoke) packed.revoke();
    return false;
  }
}

async function pcHubExportConversation(id, railTitle) {
  if (!id) return;
  const data = await pcHubChatHistoryExport(id);
  if (!data || !data.markdown) return;
  const blob = new Blob([data.markdown], { type: "text/markdown;charset=utf-8" });
  const settings =
    typeof pcHubGetSettings === "function" ? await pcHubGetSettings() : {};
  const sortByDomain = settings.documentExportSortByDomain !== false;
  let chat = null;
  if (typeof pcHubChatHistoryGet === "function") {
    try {
      chat = await pcHubChatHistoryGet(id);
    } catch (_) {
      chat = null;
    }
  }
  const h1 = String(data.markdown || "").match(/^#\s+(.+)$/m);
  // One builder for every path: {railTitle}__{numericId}_{YYYYMMDD-HHMM}.md.
  // Sources in priority order; UUID / `download` stems are skipped inside it.
  const titles = [
    railTitle,
    chat && (chat.title || chat.displayTitle),
    h1 && h1[1],
    String(data.filename || "").replace(/\.md$/i, "").trim(),
  ];
  const exportChat = chat || { id, messages: [] };
  const leaf = pcHubExportLeaf({ titles, chatId: id, chat: exportChat });
  if (sortByDomain && typeof pcHubDocumentExportPath === "function") {
    const routed = pcHubDocumentExportPath({
      baseFolder: settings.downloadFolder || "PowerCore Hub",
      leaf,
      chat: exportChat,
      sortByDomain: true,
    });
    if (!/^[a-zA-Z]:/.test(routed) && !routed.includes("..") && !routed.startsWith("/")) {
      // data: URL — Chrome honors filename (blob: does not → UUID leaf).
      const url =
        typeof pcHubMarkdownDataUrl === "function"
          ? pcHubMarkdownDataUrl(data.markdown)
          : URL.createObjectURL(blob);
      try {
        await chrome.downloads.download({
          url,
          filename: routed,
          saveAs: false,
          conflictAction: "uniquify",
        });
        return;
      } catch (_) {
        /* fall through to Save As */
      }
    }
  }
  await pcHubSaveBlobAs(blob, leaf);
}

async function pcHubExportAllConversations() {
  const btn = document.getElementById("qaConvExportAllBtn");
  if (btn) btn.disabled = true;
  try {
    if (typeof pcHubChatHistoryExportAll !== "function") return;
    const data = await pcHubChatHistoryExportAll();
    if (!data) {
      window.alert("Could not export — is Vault running?");
      return;
    }
    if (data.empty) {
      window.alert("No conversations yet.");
      return;
    }
    if (!data.blob) return;
    await pcHubSaveBlobAs(data.blob, data.filename || "powercore-chats.zip", [
      { description: "Zip archive", accept: { "application/zip": [".zip"] } },
    ]);
  } finally {
    if (btn) btn.disabled = false;
  }
}

document.getElementById("qaConvRefreshBtn").addEventListener("click", pcHubLoadConversations);
(() => {
  const exportAllBtn = document.getElementById("qaConvExportAllBtn");
  if (exportAllBtn) exportAllBtn.addEventListener("click", () => pcHubExportAllConversations());
})();
document.getElementById("qaConvPrevBtn").addEventListener("click", () => {
  if (pcHubConvPage > 0) {
    pcHubConvPage -= 1;
    pcHubRenderConversations();
  }
});
document.getElementById("qaConvNextBtn").addEventListener("click", () => {
  pcHubConvPage += 1;
  pcHubRenderConversations();
});
(() => {
  const searchEl = document.getElementById("qaConvSearch");
  if (!searchEl) return;
  let timer = null;
  const kick = () => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => {
      pcHubConvPage = 0;
      pcHubLoadConversations();
    }, 220);
  };
  searchEl.addEventListener("input", kick);
  searchEl.addEventListener("search", kick);
})();

/** Paginated custom-instruction sets (mirrors rotator prefs.instruction_sets). */
let pcHubInstrSets = [];
let pcHubInstrIndex = 0;
/** Disk-active index — what Vincent uses until Save commits the browsed page. */
let pcHubInstrActiveIndex = 0;
let pcHubInstrDeckSaveTimer = null;
const PC_HUB_INSTR_MAX = 12;

const PC_HUB_TAB_FOCUS_MODES = ["current", "all", "none"];
let pcHubTabFocusMode = "current";

function pcHubNormalizeInstrSets(prefs) {
  const raw = prefs && Array.isArray(prefs.instruction_sets) ? prefs.instruction_sets : [];
  let sets = raw
    .filter((s) => s && typeof s === "object")
    .map((s, i) => ({
      id: String(s.id || `set-${i + 1}`),
      label: String(s.label || ""),
      custom_instructions: String(s.custom_instructions || ""),
      system_prompt_override: s.system_prompt_override == null ? null : String(s.system_prompt_override),
      // Machine index for route decide — preserve across gear pager saves.
      when_hints: Array.isArray(s.when_hints) ? s.when_hints.slice(0, 3) : [],
      domains: Array.isArray(s.domains) ? s.domains.slice(0, 8) : [],
      stats: s.stats && typeof s.stats === "object" ? s.stats : undefined,
    }));
  if (!sets.length) {
    sets = [
      {
        id: "set-1",
        label: "Set 1",
        custom_instructions: String((prefs && prefs.custom_instructions) || ""),
        system_prompt_override:
          prefs && prefs.system_prompt_override != null ? String(prefs.system_prompt_override) : null,
        when_hints: [],
        domains: [],
      },
    ];
  }
  let idx = Number(prefs && prefs.instruction_set_index);
  if (!Number.isFinite(idx)) idx = 0;
  idx = Math.max(0, Math.min(idx, sets.length - 1));
  return { sets, idx };
}

function pcHubFlushInstrFieldsToCurrent() {
  if (!pcHubInstrSets.length) return;
  const cur = pcHubInstrSets[pcHubInstrIndex] || pcHubInstrSets[0];
  const customEl = document.getElementById("qaCustomInstructions");
  if (!cur || !customEl) return;
  cur.custom_instructions = customEl.value;
  // Keep any stored override/label on the slot; UI edits only the custom field.
}

function pcHubUpdateInstrActiveHint() {
  const hint = document.getElementById("qaInstrActiveHint");
  if (!hint) return;
  if (pcHubInstrIndex === pcHubInstrActiveIndex) {
    hint.hidden = true;
    hint.textContent = "";
    return;
  }
  hint.hidden = false;
  hint.textContent = `Browsing set ${pcHubInstrIndex + 1} — active is ${pcHubInstrActiveIndex + 1}. Save to activate.`;
}

function pcHubShowInstrSet(idx) {
  if (!pcHubInstrSets.length) return;
  pcHubInstrIndex = Math.max(0, Math.min(idx, pcHubInstrSets.length - 1));
  const cur = pcHubInstrSets[pcHubInstrIndex];
  const customEl = document.getElementById("qaCustomInstructions");
  const info = document.getElementById("qaInstrPageInfo");
  if (customEl) customEl.value = cur.custom_instructions || "";
  if (info) info.textContent = `${pcHubInstrIndex + 1} / ${pcHubInstrSets.length}`;
  const prev = document.getElementById("qaInstrPrev");
  const next = document.getElementById("qaInstrNext");
  const add = document.getElementById("qaInstrAdd");
  if (prev) prev.disabled = pcHubInstrIndex <= 0;
  if (next) next.disabled = pcHubInstrIndex >= pcHubInstrSets.length - 1;
  if (add) add.disabled = pcHubInstrSets.length >= PC_HUB_INSTR_MAX;
  pcHubUpdateInstrActiveHint();
}

/** Persist the deck without flipping Vincent’s live ruleset. */
async function pcHubPersistInstrDeckOnly() {
  if (typeof pcHubQuickAskPrefsPut !== "function") return;
  pcHubFlushInstrFieldsToCurrent();
  try {
    await pcHubQuickAskPrefsPut({ instruction_sets: pcHubInstrSets });
  } catch (_) {
    /* offline — in-memory deck still held until Save */
  }
}

function pcHubScheduleInstrDeckSave() {
  if (pcHubInstrDeckSaveTimer) clearTimeout(pcHubInstrDeckSaveTimer);
  pcHubInstrDeckSaveTimer = setTimeout(() => {
    pcHubInstrDeckSaveTimer = null;
    pcHubPersistInstrDeckOnly();
  }, 280);
}

function pcHubInstrShift(delta) {
  pcHubFlushInstrFieldsToCurrent();
  const last = Math.max(0, pcHubInstrSets.length - 1);
  const next = Math.max(0, Math.min(pcHubInstrIndex + delta, last));
  if (next === pcHubInstrIndex) {
    pcHubShowInstrSet(next);
    return;
  }
  pcHubShowInstrSet(next);
  // Browse only — deck already on disk; no mint here (use Add).
}

function pcHubInstrAddSet() {
  if (pcHubInstrSets.length >= PC_HUB_INSTR_MAX) {
    pcHubShowInstrSet(pcHubInstrIndex);
    return;
  }
  pcHubFlushInstrFieldsToCurrent();
  pcHubInstrSets.push({
    id: `set-${Date.now().toString(16)}`,
    label: `Set ${pcHubInstrSets.length + 1}`,
    custom_instructions: "",
    system_prompt_override: null,
  });
  pcHubShowInstrSet(pcHubInstrSets.length - 1);
  // New blank page persists; live ruleset stays on the saved active index.
  pcHubScheduleInstrDeckSave();
}

function pcHubTabFocusLabel(mode) {
  if (mode === "all") return "Page focus: all tabs";
  if (mode === "none") return "Page focus: no tabs";
  return "Page focus: current tab";
}

function pcHubApplyTabFocusUi(mode) {
  const m = PC_HUB_TAB_FOCUS_MODES.includes(mode) ? mode : "current";
  pcHubTabFocusMode = m;
  const btn = document.getElementById("qaTabFocusBtn");
  if (!btn) return;
  btn.dataset.mode = m;
  btn.classList.remove("pc-tab-focus--current", "pc-tab-focus--all", "pc-tab-focus--none");
  btn.classList.add(`pc-tab-focus--${m}`);
  const tip = pcHubTabFocusLabel(m);
  btn.title = tip;
  btn.setAttribute("aria-label", tip);
}

async function pcHubLoadTabFocusMode() {
  if (typeof pcHubGetSettings !== "function") return;
  try {
    const settings = await pcHubGetSettings();
    pcHubApplyTabFocusUi(settings && settings.tabFocusMode);
  } catch (_) {
    pcHubApplyTabFocusUi("current");
  }
}

async function pcHubPersistTabFocusMode(mode) {
  if (typeof pcHubSetSetting !== "function") return;
  try {
    await pcHubSetSetting("tabFocusMode", mode);
  } catch (_) {
    /* ignore */
  }
}

/** Apply header focus glyph and keep dropdown / attach state aligned. */
async function pcHubSetTabFocusFromUi(mode, opts) {
  const m = PC_HUB_TAB_FOCUS_MODES.includes(mode) ? mode : "current";
  const fromDropdown = !!(opts && opts.fromDropdown);
  pcHubApplyTabFocusUi(m);
  if (!fromDropdown) {
    // Cycling the header icon clears a specific-tab override.
    if (m === "all") {
      pcHubBrowserAttachMode = "all";
      pcHubBrowserAttachIds = new Set();
    } else if (m === "none") {
      pcHubBrowserAttachMode = "none";
      pcHubBrowserAttachIds = new Set();
    } else {
      pcHubBrowserAttachMode = "header";
      pcHubBrowserAttachIds = new Set();
    }
    pcHubSyncBrowserCtxSelect();
  }
  await pcHubPersistTabFocusMode(m);
}

async function pcHubCycleTabFocus() {
  const i = PC_HUB_TAB_FOCUS_MODES.indexOf(pcHubTabFocusMode);
  const next = PC_HUB_TAB_FOCUS_MODES[(i + 1) % PC_HUB_TAB_FOCUS_MODES.length];
  await pcHubSetTabFocusFromUi(next);
}

const PC_HUB_SETTINGS_PREFS_H_MIN = 140;
const PC_HUB_SETTINGS_PREFS_H_MAX = 720;
const PC_HUB_SETTINGS_INSTR_H_MIN = 88;
const PC_HUB_SETTINGS_INSTR_H_MAX = 480;

function pcHubClampSettingsPx(n, min, max) {
  const v = Number(n);
  if (!Number.isFinite(v)) return null;
  return Math.max(min, Math.min(max, Math.round(v)));
}

/** Restore saved ⚙ sash heights (prefs ↔ conversations, instructions ↔ toggles). */
async function pcHubApplySettingsSashSizes() {
  const prefsPane = document.getElementById("qaSettingsPrefs");
  const instrBlock = document.getElementById("qaSettingsInstrBlock");
  if (!prefsPane || !instrBlock || typeof pcHubGetSettings !== "function") return;
  let settings = {};
  try {
    settings = await pcHubGetSettings();
  } catch (_) {
    return;
  }
  const prefsH = pcHubClampSettingsPx(
    settings.settingsPrefsHeight,
    PC_HUB_SETTINGS_PREFS_H_MIN,
    PC_HUB_SETTINGS_PREFS_H_MAX
  );
  const instrH = pcHubClampSettingsPx(
    settings.settingsInstrHeight,
    PC_HUB_SETTINGS_INSTR_H_MIN,
    PC_HUB_SETTINGS_INSTR_H_MAX
  );
  if (prefsH != null) prefsPane.style.flex = `0 0 ${prefsH}px`;
  else prefsPane.style.flex = "";
  if (instrH != null) {
    instrBlock.style.flex = `0 0 ${instrH}px`;
    instrBlock.style.height = `${instrH}px`;
  } else {
    instrBlock.style.flex = "";
    instrBlock.style.height = "";
  }
}

function pcHubPersistSettingsSashSizes() {
  if (typeof pcHubSetSetting !== "function") return;
  const prefsPane = document.getElementById("qaSettingsPrefs");
  const instrBlock = document.getElementById("qaSettingsInstrBlock");
  if (prefsPane) {
    const h = pcHubClampSettingsPx(
      prefsPane.getBoundingClientRect().height,
      PC_HUB_SETTINGS_PREFS_H_MIN,
      PC_HUB_SETTINGS_PREFS_H_MAX
    );
    if (h != null) pcHubSetSetting("settingsPrefsHeight", h).catch(() => {});
  }
  if (instrBlock) {
    const h = pcHubClampSettingsPx(
      instrBlock.getBoundingClientRect().height,
      PC_HUB_SETTINGS_INSTR_H_MIN,
      PC_HUB_SETTINGS_INSTR_H_MAX
    );
    if (h != null) pcHubSetSetting("settingsInstrHeight", h).catch(() => {});
  }
}

/**
 * Wire drag handles in the Vincent ⚙ panel.
 * - qaSettingsSashPrefs: Chat preferences ↔ Previous conversations
 * - qaSettingsSashInstr: custom instructions ↔ toggles/Save
 */
function pcHubWireSettingsSashes() {
  const split = document.getElementById("qaSettingsSplit");
  const prefsPane = document.getElementById("qaSettingsPrefs");
  const instrBlock = document.getElementById("qaSettingsInstrBlock");
  const sashPrefs = document.getElementById("qaSettingsSashPrefs");
  const sashInstr = document.getElementById("qaSettingsSashInstr");
  if (!split || !prefsPane || !instrBlock || !sashPrefs || !sashInstr) return;
  if (sashPrefs.dataset.wired === "1") return;
  sashPrefs.dataset.wired = "1";
  sashInstr.dataset.wired = "1";

  function bindSash(sash, onMove) {
    const startDrag = (clientY) => {
      const startY = clientY;
      const startPrefsH = prefsPane.getBoundingClientRect().height;
      const startInstrH = instrBlock.getBoundingClientRect().height;
      const splitH = split.getBoundingClientRect().height;
      sash.classList.add("pc-ask-sash--active");
      document.body.classList.add("pc-ask-sash-dragging");

      const onPointerMove = (ev) => {
        const dy = ev.clientY - startY;
        onMove(dy, { startPrefsH, startInstrH, splitH });
      };
      const endDrag = () => {
        sash.classList.remove("pc-ask-sash--active");
        document.body.classList.remove("pc-ask-sash-dragging");
        window.removeEventListener("pointermove", onPointerMove);
        window.removeEventListener("pointerup", endDrag);
        window.removeEventListener("pointercancel", endDrag);
        pcHubPersistSettingsSashSizes();
      };
      window.addEventListener("pointermove", onPointerMove);
      window.addEventListener("pointerup", endDrag);
      window.addEventListener("pointercancel", endDrag);
    };

    sash.addEventListener("pointerdown", (ev) => {
      if (ev.button != null && ev.button !== 0) return;
      ev.preventDefault();
      sash.setPointerCapture?.(ev.pointerId);
      startDrag(ev.clientY);
    });

    sash.addEventListener("keydown", (ev) => {
      const step = ev.shiftKey ? 24 : 8;
      let dy = 0;
      if (ev.key === "ArrowUp") dy = -step;
      else if (ev.key === "ArrowDown") dy = step;
      else return;
      ev.preventDefault();
      const startPrefsH = prefsPane.getBoundingClientRect().height;
      const startInstrH = instrBlock.getBoundingClientRect().height;
      const splitH = split.getBoundingClientRect().height;
      onMove(dy, { startPrefsH, startInstrH, splitH });
      pcHubPersistSettingsSashSizes();
    });
  }

  bindSash(sashPrefs, (dy, ctx) => {
    const maxPrefs = Math.max(
      PC_HUB_SETTINGS_PREFS_H_MIN,
      ctx.splitH - 96 - 7
    );
    const next = pcHubClampSettingsPx(
      ctx.startPrefsH + dy,
      PC_HUB_SETTINGS_PREFS_H_MIN,
      Math.min(PC_HUB_SETTINGS_PREFS_H_MAX, maxPrefs)
    );
    if (next == null) return;
    prefsPane.style.flex = `0 0 ${next}px`;
  });

  bindSash(sashInstr, (dy, ctx) => {
    const next = pcHubClampSettingsPx(
      ctx.startInstrH + dy,
      PC_HUB_SETTINGS_INSTR_H_MIN,
      PC_HUB_SETTINGS_INSTR_H_MAX
    );
    if (next == null) return;
    instrBlock.style.flex = `0 0 ${next}px`;
    instrBlock.style.height = `${next}px`;
  });
}

async function openAskSettings() {
  const panel = document.getElementById("qaSettingsPanel");
  const status = document.getElementById("qaSettingsStatus");
  panel.hidden = false;
  status.textContent = "Loading…";
  pcHubWireSettingsSashes();
  const prefs = await pcHubQuickAskPrefsGet();
  const norm = pcHubNormalizeInstrSets(prefs || {});
  pcHubInstrSets = norm.sets;
  pcHubInstrIndex = norm.idx;
  pcHubInstrActiveIndex = norm.idx;
  pcHubShowInstrSet(pcHubInstrIndex);
  status.textContent = prefs ? "" : "Could not load prefs — is Vault running a recent build?";
  const thinkToggle = document.getElementById("qaShowThinkingToggle");
  if (thinkToggle) thinkToggle.checked = pcHubShowThinking;
  await pcHubApplySettingsSashSizes();
  pcHubLoadConversations();
}

function closeAskSettings() {
  document.getElementById("qaSettingsPanel").hidden = true;
}

document.getElementById("qaSettingsBtn").addEventListener("click", () => {
  const panel = document.getElementById("qaSettingsPanel");
  if (panel.hidden) openAskSettings();
  else closeAskSettings();
});
document.getElementById("qaSettingsClose").addEventListener("click", closeAskSettings);
document.getElementById("qaShowThinkingToggle").addEventListener("change", (e) => {
  pcHubShowThinking = !!e.target.checked;
  pcHubShowThinkingLoaded = true;
  pcHubShowThinkingUserSet = true; // wins over a background load that resolves after this
  renderAskTranscript();
  pcHubChatUiPrefsPut({ show_thinking: pcHubShowThinking });
});
const qaUpsellTipsToggle = document.getElementById("qaUpsellTipsToggle");
if (qaUpsellTipsToggle) {
  qaUpsellTipsToggle.addEventListener("change", (e) => {
    const on = !!e.target.checked;
    pcHubChatUiPrefsPut({ upsell_toasts: { enabled: on } }).then(() => {
      if (!on && typeof pcHubHideUpsellToast === "function") pcHubHideUpsellToast();
    });
  });
}
function pcHubClipTitle(line) {
  const t = String(line || "").replace(/\s+/g, " ").trim();
  if (!t) return "New chat";
  return t.length > 48 ? `${t.slice(0, 45)}…` : t;
}

/** Prefer first coherent assistant heading/paragraph. */
function pcHubAssistantSemanticTitle(messages) {
  const list = Array.isArray(messages) ? messages : [];
  const banner =
    /^(turns an article|##?\s*turns an article|two-lane adopt|ranks saved and\/or pasted)\b/i;
  for (const m of list) {
    if (!m || m.role !== "assistant") continue;
    const body = String(m.content || "").trim();
    if (!body) continue;
    for (const part of body.split(/\n/)) {
      let candidate = part.replace(/\s+/g, " ").trim();
      if (!candidate) continue;
      const heading = candidate.match(/^#{1,6}\s+(.+)$/);
      if (heading) candidate = heading[1].trim();
      if (!candidate || banner.test(candidate)) continue;
      if (/^\/run\b/i.test(candidate)) continue;
      return pcHubClipTitle(candidate);
    }
  }
  return "";
}

function pcHubTitleFromMessages(messages) {
  const list = Array.isArray(messages) ? messages : [];
  const semantic = pcHubAssistantSemanticTitle(list);
  const firstUser = list.find((m) => m && m.role === "user" && String(m.content || "").trim());
  if (!firstUser) return semantic || "New chat";
  let raw = String(firstUser.content || "").trim();
  const firstLine = (raw.split(/\n/).find((p) => p.replace(/\s+/g, " ").trim()) || "").trim();
  // Bare /run <skill-id> → body title (never leave the skill id as the lasting title).
  if (/^\/run\s+[a-z][\w.-]*\s*$/i.test(firstLine)) {
    return semantic || "New chat";
  }
  // Slash commands: "/search quantum" → "Search: quantum" (tab-readable).
  const slash = raw.match(/^\/([a-z][\w-]*)\s*([\s\S]*)$/i);
  if (slash) {
    const verb = slash[1].charAt(0).toUpperCase() + slash[1].slice(1).toLowerCase();
    const rest = (slash[2] || "").replace(/\s+/g, " ").trim();
    if (verb.toLowerCase() === "run") {
      if (semantic) return semantic;
      const bits = rest.split(/\s+/);
      if (bits.length >= 2) {
        raw = bits.slice(1).join(" ");
      } else {
        return "New chat";
      }
    } else {
      raw = rest ? `${verb}: ${rest}` : verb;
    }
  }
  let line = "";
  for (const part of raw.split(/\n/)) {
    const candidate = part.replace(/\s+/g, " ").trim();
    if (candidate) {
      line = candidate;
      break;
    }
  }
  if (!line) return semantic || "New chat";
  const chatty = /^(hey|hi|hello|please|can you|could you|would you|i need|i want)\b[\s,:—\-]*/i;
  const stripped = line.replace(chatty, "").trim();
  if (stripped.length >= 8) {
    line = stripped.charAt(0).toUpperCase() + stripped.slice(1);
  }
  return pcHubClipTitle(line);
}

function pcHubEnsureOpenTabEntry(id, title) {
  if (!id) return;
  const existing = pcHubOpenTabs.find((t) => t.id === id);
  if (existing) {
    if (title) existing.title = title;
    return;
  }
  pcHubOpenTabs.unshift({
    id,
    title: title || "New chat",
  });
  while (pcHubOpenTabs.length > PC_HUB_OPEN_TABS_MAX) {
    pcHubOpenTabs.pop();
  }
}

async function pcHubPersistOpenTabs() {
  try {
    await chrome.storage.local.set({
      [PC_HUB_OPEN_TABS_KEY]: {
        tabs: pcHubOpenTabs.slice(0, PC_HUB_OPEN_TABS_MAX),
        activeId: pcHubActiveChatId || null,
        page: pcHubOpenTabsPage,
      },
    });
  } catch (_) {
    /* ignore */
  }
}

async function pcHubLoadOpenTabs() {
  if (pcHubOpenTabsReady) return;
  pcHubOpenTabsReady = true;
  try {
    const data = await chrome.storage.local.get(PC_HUB_OPEN_TABS_KEY);
    const blob = data && data[PC_HUB_OPEN_TABS_KEY];
    if (blob && Array.isArray(blob.tabs)) {
      pcHubOpenTabs = blob.tabs
        .filter((t) => t && t.id)
        .slice(0, PC_HUB_OPEN_TABS_MAX)
        .map((t) => ({ id: String(t.id), title: String(t.title || "New chat").slice(0, 48) }));
      pcHubOpenTabsPage = Math.max(0, Number(blob.page) || 0);
    }
  } catch (_) {
    /* ignore */
  }
  pcHubRenderOpenTabs();
}

function pcHubWireOpenTabsWheel() {
  const wrap = document.getElementById("qaOpenTabs");
  if (!wrap || pcHubOpenTabsWheelBound) return;
  pcHubOpenTabsWheelBound = true;
  wrap.addEventListener(
    "wheel",
    (e) => {
      const totalPages = Math.max(1, Math.ceil(pcHubOpenTabs.length / PC_HUB_OPEN_TABS_PAGE));
      if (totalPages <= 1) return;
      const delta = e.deltaY || e.deltaX;
      if (!delta) return;
      e.preventDefault();
      e.stopPropagation();
      const dir = delta > 0 ? 1 : -1;
      const next = Math.min(totalPages - 1, Math.max(0, pcHubOpenTabsPage + dir));
      if (next === pcHubOpenTabsPage) return;
      pcHubOpenTabsPage = next;
      pcHubPersistOpenTabs();
      pcHubRenderOpenTabs();
    },
    { passive: false }
  );
}

function pcHubBrowserTabTitle(tab) {
  const raw = String((tab && (tab.title || tab.url)) || "(untitled)").trim() || "(untitled)";
  return raw.length > 48 ? `${raw.slice(0, 45)}…` : raw;
}

async function pcHubQueryBrowserTabs() {
  try {
    if (typeof chrome === "undefined" || !chrome.tabs || typeof chrome.tabs.query !== "function") {
      return [];
    }
    const tabs = await chrome.tabs.query({ currentWindow: true });
    const out = [];
    for (const tab of tabs || []) {
      if (!tab || tab.id == null) continue;
      const url = String(tab.url || "");
      if (typeof pcHubTabIsInjectable === "function" && !pcHubTabIsInjectable(url)) continue;
      out.push({
        id: Number(tab.id),
        title: pcHubBrowserTabTitle(tab),
        url,
        active: !!tab.active,
      });
      if (out.length >= PC_HUB_BROWSER_TABS_MAX) break;
    }
    return out;
  } catch (_) {
    return [];
  }
}

async function pcHubApplyBrowserCtxChoice(value) {
  const v = String(value || "");
  if (v === "__all__") {
    pcHubBrowserAttachMode = "all";
    pcHubBrowserAttachIds = new Set();
    await pcHubSetTabFocusFromUi("all", { fromDropdown: true });
  } else if (v === "__none__") {
    pcHubBrowserAttachMode = "none";
    pcHubBrowserAttachIds = new Set();
    await pcHubSetTabFocusFromUi("none", { fromDropdown: true });
  } else if (v === "__current__" || v === "__header__") {
    pcHubBrowserAttachMode = "header";
    pcHubBrowserAttachIds = new Set();
    await pcHubSetTabFocusFromUi("current", { fromDropdown: true });
  } else {
    const id = Number(v);
    if (!Number.isFinite(id)) return;
    pcHubBrowserAttachMode = "tabs";
    pcHubBrowserAttachIds = new Set([id]);
    // Specific tab → header glyph shows “current” (focused); capture uses that tab id.
    await pcHubSetTabFocusFromUi("current", { fromDropdown: true });
  }
  pcHubSyncBrowserCtxSelect();
}

function pcHubSyncBrowserCtxSelect() {
  const sel = document.getElementById("qaBrowserCtx");
  if (!sel) return;
  const keepOpen = document.activeElement === sel;
  const opts = [
    `<option value="__current__">Current tab</option>`,
    `<option value="__all__">All tabs</option>`,
    `<option value="__none__">No page context</option>`,
  ];
  for (const tab of pcHubBrowserTabsCache) {
    const mark = tab.active ? " · active" : "";
    opts.push(
      `<option value="${pcHubEscapeHtml(String(tab.id))}">${pcHubEscapeHtml(tab.title)}${mark}</option>`
    );
  }
  sel.innerHTML = opts.join("");
  let want = "__current__";
  if (pcHubBrowserAttachMode === "all") want = "__all__";
  else if (pcHubBrowserAttachMode === "none") want = "__none__";
  else if (pcHubBrowserAttachMode === "tabs" && pcHubBrowserAttachIds.size === 1) {
    want = String([...pcHubBrowserAttachIds][0]);
  } else if (pcHubBrowserAttachMode === "header") {
    // Mirror header glyph when no specific tab is pinned.
    if (pcHubTabFocusMode === "all") want = "__all__";
    else if (pcHubTabFocusMode === "none") want = "__none__";
    else want = "__current__";
  }
  if ([...sel.options].some((o) => o.value === want)) sel.value = want;
  else sel.value = "__current__";
  if (!sel.dataset.bound) {
    sel.dataset.bound = "1";
    sel.addEventListener("change", () => {
      pcHubApplyBrowserCtxChoice(sel.value);
    });
    sel.addEventListener("focus", () => {
      pcHubRefreshBrowserTabsUi();
    });
  }
  if (keepOpen) {
    try {
      sel.focus();
    } catch (_) {
      /* ignore */
    }
  }
}

function pcHubWireBrowserTabListeners() {
  if (pcHubBrowserTabsListenersBound) return;
  if (typeof chrome === "undefined" || !chrome.tabs) return;
  pcHubBrowserTabsListenersBound = true;
  const kick = () => {
    if (typeof pcHubRefreshBrowserTabsUi === "function") pcHubRefreshBrowserTabsUi();
  };
  try {
    if (chrome.tabs.onCreated && chrome.tabs.onCreated.addListener) chrome.tabs.onCreated.addListener(kick);
    if (chrome.tabs.onRemoved && chrome.tabs.onRemoved.addListener) chrome.tabs.onRemoved.addListener(kick);
    if (chrome.tabs.onActivated && chrome.tabs.onActivated.addListener) chrome.tabs.onActivated.addListener(kick);
    if (chrome.tabs.onUpdated && chrome.tabs.onUpdated.addListener) {
      chrome.tabs.onUpdated.addListener((_id, change) => {
        if (change && (change.title != null || change.url != null || change.status === "complete")) kick();
      });
    }
  } catch (_) {
    pcHubBrowserTabsListenersBound = false;
  }
}

async function pcHubRefreshBrowserTabsUi() {
  pcHubWireBrowserTabListeners();
  pcHubBrowserTabsCache = await pcHubQueryBrowserTabs();
  if (pcHubBrowserAttachMode === "tabs") {
    const alive = new Set(pcHubBrowserTabsCache.map((t) => t.id));
    pcHubBrowserAttachIds = new Set([...pcHubBrowserAttachIds].filter((id) => alive.has(id)));
    if (!pcHubBrowserAttachIds.size) {
      pcHubBrowserAttachMode = "header";
      // Keep header glyph as-is; dropdown falls back to Current/All/None from glyph.
    }
  }
  pcHubSyncBrowserCtxSelect();
}

function pcHubRenderOpenTabs() {
  const rail = document.getElementById("qaOpenTabsRail");
  const wrap = document.getElementById("qaOpenTabs");
  const prev = document.getElementById("qaTabsPrev");
  const next = document.getElementById("qaTabsNext");
  if (!rail || !wrap) return;
  pcHubWireOpenTabsWheel();

  if (!pcHubOpenTabs.length && !pcHubActiveChatId) {
    wrap.hidden = true;
    rail.innerHTML = "";
    return;
  }
  wrap.hidden = false;

  // Ensure active blank/new session appears in the strip.
  if (pcHubActiveChatId) {
    pcHubEnsureOpenTabEntry(pcHubActiveChatId, pcHubTitleFromMessages(pcHubAskMessages));
  } else if (pcHubAskMessages.length) {
    // Unsaved draft — show as ephemeral "Draft" without id until persist.
    /* keep strip from prior tabs only */
  }

  const totalPages = Math.max(1, Math.ceil(pcHubOpenTabs.length / PC_HUB_OPEN_TABS_PAGE));
  pcHubOpenTabsPage = Math.min(Math.max(0, pcHubOpenTabsPage), totalPages - 1);
  const start = pcHubOpenTabsPage * PC_HUB_OPEN_TABS_PAGE;
  const slice = pcHubOpenTabs.slice(start, start + PC_HUB_OPEN_TABS_PAGE);

  rail.innerHTML = slice
    .map((tab) => {
      const selected = tab.id === pcHubActiveChatId;
      const live = pcHubLiveById.get(tab.id);
      const busy = selected ? !!pcHubAskBusy : !!(live && live.busy);
      const busyMark = busy
        ? `<span class="pc-ask-tab__busy" title="Generating…" aria-label="Generating"></span>`
        : "";
      return `<div class="pc-ask-tab-wrap${selected ? " pc-ask-tab-wrap--active" : ""}" data-id="${pcHubEscapeHtml(tab.id)}">
        <button type="button" class="pc-ask-tab" role="tab" data-id="${pcHubEscapeHtml(tab.id)}" aria-selected="${selected ? "true" : "false"}" title="${pcHubEscapeHtml(tab.title)}">
          <span class="pc-ask-tab__title">${pcHubEscapeHtml(tab.title)}</span>
          ${busyMark}
        </button>
        <button type="button" class="pc-ask-tab__close" data-close="${pcHubEscapeHtml(tab.id)}" title="Close tab" aria-label="Close tab">×</button>
      </div>`;
    })
    .join("");

  rail.querySelectorAll(".pc-ask-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      pcHubSwitchOpenTab(btn.getAttribute("data-id"));
    });
  });
  rail.querySelectorAll(".pc-ask-tab__close").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const close = btn.getAttribute("data-close");
      if (close) pcHubCloseOpenTab(close);
    });
  });

  if (prev) {
    prev.hidden = totalPages <= 1;
    prev.disabled = pcHubOpenTabsPage <= 0;
  }
  if (next) {
    next.hidden = totalPages <= 1;
    next.disabled = pcHubOpenTabsPage >= totalPages - 1;
  }
}

async function pcHubSwitchOpenTab(id, opts) {
  if (!id || id === pcHubActiveChatId) return;
  const skipPark = !!(opts && opts.skipPark);
  // Park current session in memory (including in-flight generation) — never block on busy.
  if (!skipPark && pcHubActiveChatId) {
    if (pcHubAskMessages.some((m) => !m.pending && !m.error)) {
      pcHubPersistActiveChat();
    }
    pcHubSnapshotActiveToLive();
    pcHubEnsureOpenTabEntry(pcHubActiveChatId, pcHubTitleFromMessages(pcHubAskMessages));
  }

  const live = pcHubLiveById.get(id);
  let messages;
  let title;
  if (live && Array.isArray(live.messages) && live.messages.length) {
    messages = live.messages;
    title = pcHubTitleFromMessages(messages);
    pcHubAskMessages = messages;
    pcHubAskBusy = !!live.busy;
    pcHubAskGeneration = live.generation;
    pcHubPendingChipJob = live.pendingChipJob || "";
  } else {
    const chat = await pcHubChatHistoryGet(id);
    messages = pcHubMessagesFromHistoryChat(chat);
    title = (chat && chat.title) || pcHubTitleFromMessages(messages);
    pcHubAskMessages = messages;
    pcHubAskBusy = false;
    // Do not bump generation — that would orphan a still-running park for another id.
    pcHubPendingChipJob = "";
    pcHubLiveById.set(id, {
      messages,
      busy: false,
      generation: pcHubAskGeneration,
      pendingChipJob: "",
    });
  }
  pcHubActiveChatId = id;
  pcHubEnsureOpenTabEntry(id, title);
  const idx = pcHubOpenTabs.findIndex((t) => t.id === id);
  if (idx >= 0) pcHubOpenTabsPage = Math.floor(idx / PC_HUB_OPEN_TABS_PAGE);
  await pcHubPersistOpenTabs();
  pcHubRenderOpenTabs();
  renderAskTranscript();
  syncAskSendEnabled();
  const askBtn = document.getElementById("qaAskBtn");
  if (askBtn) askBtn.disabled = !!pcHubAskBusy;
}

async function pcHubCloseOpenTab(id) {
  if (!id) return;
  const wasActive = pcHubActiveChatId === id;
  // Park before removing so an in-flight completion can still finish + persist.
  if (wasActive && pcHubActiveChatId) {
    if (pcHubAskMessages.some((m) => !m.pending && !m.error)) {
      pcHubPersistActiveChat();
    }
    pcHubSnapshotActiveToLive();
  }
  pcHubOpenTabs = pcHubOpenTabs.filter((t) => t.id !== id);
  if (wasActive) {
    const next = pcHubOpenTabs[0];
    if (next) {
      await pcHubSwitchOpenTab(next.id, { skipPark: true });
      return;
    }
    pcHubClearAskThread({ keepTabs: true });
  }
  await pcHubPersistOpenTabs();
  pcHubRenderOpenTabs();
}

/**
 * Start a blank thread without discarding other open tabs.
 * @param {{ keepTabs?: boolean }} opts
 */
function pcHubClearAskThread(opts) {
  const keepTabs = !!(opts && opts.keepTabs);
  // Park the leaving thread (including in-flight) so New chat never kills a completion.
  if (pcHubActiveChatId) {
    if (pcHubAskMessages.some((m) => !m.pending && !m.error)) {
      pcHubPersistActiveChat();
    }
    pcHubSnapshotActiveToLive();
    if (!keepTabs) {
      pcHubEnsureOpenTabEntry(pcHubActiveChatId, pcHubTitleFromMessages(pcHubAskMessages));
    }
  }
  // Fresh visible session — do not mutate parked live.generation values.
  pcHubAskGeneration = 0;
  pcHubAskBusy = false;
  pcHubAskMessages = [];
  pcHubActiveChatId = null;
  pcHubPendingChipJob = "";
  if (typeof pcHubResetEmptyStateChips === "function") pcHubResetEmptyStateChips();
  if (!keepTabs) {
    pcHubActiveChatId = pcHubMintChatId();
    pcHubEnsureOpenTabEntry(pcHubActiveChatId, "New chat");
    pcHubOpenTabsPage = 0;
    pcHubPersistOpenTabs();
  }
  pcHubRenderOpenTabs();
  renderAskTranscript();
  const askBtn = document.getElementById("qaAskBtn");
  if (askBtn) askBtn.disabled = false;
  const messageEl = document.getElementById("qaMessage");
  if (messageEl) {
    messageEl.value = "";
    messageEl.focus();
  }
  syncAskSendEnabled();
}

function pcHubParseClearSlash(text) {
  const t = String(text || "").trim();
  if (/^\/clear(?:\s|$)/i.test(t)) return { command: "clear" };
  return null;
}

async function pcHubPopoutVincent() {
  try {
    if (pcHubAskMessages.some((m) => !m.pending && !m.error)) {
      pcHubPersistActiveChat();
    }
    await pcHubPersistOpenTabs();
    const url = chrome.runtime.getURL("gallery.html") + "?vincent=1";
    await chrome.windows.create({
      url,
      type: "popup",
      width: 520,
      height: 780,
      focused: true,
    });
  } catch (err) {
    console.warn("Vincent popout failed", err);
  }
}

document.getElementById("qaNewChatBtn").addEventListener("click", () => {
  pcHubClearAskThread();
});
const qaPopoutBtn = document.getElementById("qaPopoutBtn");
if (qaPopoutBtn) {
  qaPopoutBtn.addEventListener("click", () => {
    pcHubPopoutVincent();
  });
}
const qaTabsPrev = document.getElementById("qaTabsPrev");
const qaTabsNext = document.getElementById("qaTabsNext");
if (qaTabsPrev) {
  qaTabsPrev.addEventListener("click", () => {
    if (pcHubOpenTabsPage <= 0) return;
    pcHubOpenTabsPage -= 1;
    pcHubPersistOpenTabs();
    pcHubRenderOpenTabs();
  });
}
if (qaTabsNext) {
  qaTabsNext.addEventListener("click", () => {
    const totalPages = Math.max(1, Math.ceil(pcHubOpenTabs.length / PC_HUB_OPEN_TABS_PAGE));
    if (pcHubOpenTabsPage >= totalPages - 1) return;
    pcHubOpenTabsPage += 1;
    pcHubPersistOpenTabs();
    pcHubRenderOpenTabs();
  });
}
pcHubWireOpenTabsWheel();
pcHubRefreshBrowserTabsUi();
document.getElementById("qaSettingsSave").addEventListener("click", async () => {
  const status = document.getElementById("qaSettingsStatus");
  const btn = document.getElementById("qaSettingsSave");
  btn.disabled = true;
  status.textContent = "Saving…";
  if (pcHubInstrDeckSaveTimer) {
    clearTimeout(pcHubInstrDeckSaveTimer);
    pcHubInstrDeckSaveTimer = null;
  }
  pcHubFlushInstrFieldsToCurrent();
  const cur = pcHubInstrSets[pcHubInstrIndex] || { custom_instructions: "", system_prompt_override: null };
  const saved = await pcHubQuickAskPrefsPut({
    custom_instructions: cur.custom_instructions || "",
    system_prompt_override: cur.system_prompt_override || null,
    instruction_sets: pcHubInstrSets,
    instruction_set_index: pcHubInstrIndex,
  });
  btn.disabled = false;
  if (!saved) {
    status.textContent = "Save failed — check Vault is running.";
    return;
  }
  if (saved && Array.isArray(saved.instruction_sets)) {
    const norm = pcHubNormalizeInstrSets(saved);
    pcHubInstrSets = norm.sets;
    pcHubInstrIndex = norm.idx;
    pcHubInstrActiveIndex = norm.idx;
    pcHubShowInstrSet(pcHubInstrIndex);
  } else {
    pcHubInstrActiveIndex = pcHubInstrIndex;
    pcHubUpdateInstrActiveHint();
  }
  status.textContent = "Saved — this page is now active.";
  setTimeout(() => {
    if (status.textContent.startsWith("Saved")) status.textContent = "";
  }, 1800);
});

const qaInstrPrev = document.getElementById("qaInstrPrev");
const qaInstrNext = document.getElementById("qaInstrNext");
const qaInstrAdd = document.getElementById("qaInstrAdd");
if (qaInstrPrev) qaInstrPrev.addEventListener("click", () => pcHubInstrShift(-1));
if (qaInstrNext) qaInstrNext.addEventListener("click", () => pcHubInstrShift(1));
if (qaInstrAdd) qaInstrAdd.addEventListener("click", () => pcHubInstrAddSet());
const qaCustomInstructions = document.getElementById("qaCustomInstructions");
if (qaCustomInstructions) {
  qaCustomInstructions.addEventListener("input", () => {
    pcHubFlushInstrFieldsToCurrent();
    // Persist page text while browsing; does not activate until Save.
    pcHubScheduleInstrDeckSave();
  });
}

const qaTabFocusBtn = document.getElementById("qaTabFocusBtn");
if (qaTabFocusBtn) {
  qaTabFocusBtn.addEventListener("click", () => {
    pcHubCycleTabFocus();
  });
}
pcHubLoadTabFocusMode();

renderAskTranscript();

// Guards against a fast double-trigger racing — only the LAST call's result
// is ever applied to the composer; an older slower call that resolves later drops.
let pcHubVaultCheckSeq = 0;

async function refreshVaultStatus() {
  const seq = ++pcHubVaultCheckSeq;
  const dot = document.getElementById("vaultStatusDot");
  const text = document.getElementById("vaultStatusText");
  text.textContent = "Checking Vault…";
  // Only wipe the composer host if it isn't showing one yet — Ask↔Hub
  // refreshes must not discard draft / provider / mid-flight answers.
  // Offline placeholder uses a disabled #qaProvider, so treat that as
  // "not a live composer" and allow upgrade once Vault comes back.
  const liveComposer = document.getElementById("qaProvider") && !document.getElementById("qaProvider").disabled;
  if (!liveComposer) {
    renderQuickAskOffline("Checking Vault…");
  }

  const health = await pcHubVaultHealth();
  if (seq !== pcHubVaultCheckSeq) return;
  const paired = health.online && (await pcHubVaultIsPaired());
  if (seq !== pcHubVaultCheckSeq) return;
  dot.className = "pc-vault-dot " + (health.online ? "pc-vault-dot--online" : "pc-vault-dot--offline");
  text.textContent = !health.online ? "Vault not connected" : paired ? "Vault connected" : "Vault is running — connect this browser";
  document.getElementById("btnVaultPair").hidden = !health.online || paired;
  if (seq !== pcHubVaultCheckSeq) return;

  if (!health.online) {
    renderQuickAskOffline("The Vault service isn't running. In Vault click Start service, then Retry here. Page scrape/zip still works from the box below.");
    return;
  }

  pcHubHydrateActiveChat();
  pcHubLoadShowThinkingPref();

  const providersResult = await pcHubQuickAskProviders();
  if (seq !== pcHubVaultCheckSeq) return;
  if (!providersResult.ok) {
    if (providersResult.reason === "not_found") {
      renderQuickAskOffline("Vincent needs a newer version of Vault than the one currently running.");
    } else {
      renderQuickAskOffline("Vault is connected, but Vincent isn't responding right now.");
    }
    return;
  }

  const prefs = await pcHubQuickAskPrefsGet();
  if (seq !== pcHubVaultCheckSeq) return;
  // Ungated /v1/quickask/prefs should always be writable when Vault is new enough;
  // older Vault may only expose Rotator prefs (null when locked).
  const nowWritable = prefs !== null;

  const existingProviderEl = document.getElementById("qaProvider");
  if (existingProviderEl) {
    const haveKey = pcHubProviderSetKey(
      Array.from(existingProviderEl.options, (o) => ({ provider: o.value }))
    );
    const nowKey = pcHubProviderSetKey(providersResult.providers);
    const hadSetDefaultBtn = !!document.getElementById("qaSetDefaultBtn");
    if (haveKey === nowKey && hadSetDefaultBtn === nowWritable) {
      pcHubPrefsWritable = nowWritable;
      return;
    }
  }

  pcHubPrefsWritable = nowWritable;
  const seed = pcHubSeedProviderFromPrefs(providersResult.providers, prefs);
  renderQuickAskComposer(providersResult.providers, seed);
}

document.getElementById("btnVaultRefresh").addEventListener("click", refreshVaultStatus);

// "Connect to Vault": Vault shows "Connect Browser Hub?" with the same 6-digit code; on Allow the
// token is stored and every later Vault call carries it.
const PC_HUB_PAIR_FAIL = {
  denied: "Vault said no. Click Connect to Vault to try again.",
  expired: "No answer from Vault in time. Click Connect to Vault to try again.",
  offline: "Vault isn't reachable. Start the Vault service, then try again.",
  old_vault: "This Vault is too old to connect. Update Vault, then try again.",
  refused: "Vault refused the request. Try again in a moment.",
};
document.getElementById("btnVaultPair").addEventListener("click", async () => {
  const btn = document.getElementById("btnVaultPair");
  const text = document.getElementById("vaultStatusText");
  btn.disabled = true;
  text.textContent = "Asking Vault…";
  const result = await pcHubVaultPairStart((code) => {
    text.textContent = "In the Vault window, click Allow (code " + code + ")";
  });
  btn.disabled = false;
  if (result.ok) {
    refreshVaultStatus();
    return;
  }
  text.textContent = PC_HUB_PAIR_FAIL[result.reason] || PC_HUB_PAIR_FAIL.refused;
});

refreshVaultStatus();
