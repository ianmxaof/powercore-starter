// Loads extension/gallery.html into jsdom exactly as the side panel does (same <script> order,
// real files, shared global scope) against a stubbed `chrome` and a stubbed Vault. Nothing real
// is touched: no network, no browser, no bookmarks.
//
// jsdom is NOT a repo dependency. Point at an install with PC_HUB_JSDOM_DIR=<dir containing
// node_modules/jsdom>; without it the DOM smoke tests skip.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const EXT = path.join(__dirname, "..", "..", "extension");

function loadJsdom() {
  try {
    const paths = [process.env.PC_HUB_JSDOM_DIR, __dirname].filter(Boolean);
    return require(require.resolve("jsdom", { paths })).JSDOM;
  } catch (_) {
    return null;
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Wait until pending promise chains / short timers have drained (UI code is async-callback heavy).
async function flush(rounds = 6) {
  for (let i = 0; i < rounds; i++) await sleep(8);
}

function makeStorage(initial) {
  const data = { ...(initial || {}) };
  const hooks = { failNextSet: false };
  const pick = (keys) => {
    if (keys == null) return { ...data };
    const list = typeof keys === "string" ? [keys] : Array.isArray(keys) ? keys : Object.keys(keys);
    const out = {};
    for (const k of list) if (k in data) out[k] = JSON.parse(JSON.stringify(data[k]));
    return out;
  };
  const area = {
    data,
    hooks,
    get(keys, cb) {
      const res = pick(keys);
      if (typeof cb === "function") return void cb(res);
      return Promise.resolve(res);
    },
    set(obj, cb) {
      if (hooks.failNextSet) {
        hooks.failNextSet = false;
        const err = new Error("QUOTA_BYTES quota exceeded");
        if (typeof cb === "function") return void cb();
        return Promise.reject(err);
      }
      for (const [k, v] of Object.entries(obj)) data[k] = JSON.parse(JSON.stringify(v));
      if (typeof cb === "function") return void cb();
      return Promise.resolve();
    },
  };
  return area;
}

/**
 * opts:
 *   vault(path, method, body) -> {status, body} | Error     (default: a healthy Vault with one provider)
 *   tab: {id,url,title}                                      active tab
 *   scan: {pageUrl,pageTitle,items:[]}                       what the Gallery "Scan this tab" injection returns
 *   extract: {...}                                           what pcHubExtractPage returns (Vincent jobs)
 *   bookmarks: tree                                          chrome.bookmarks.getTree result
 *   storage: initial chrome.storage.local content
 */
async function boot(opts = {}) {
  const JSDOM = loadJsdom();
  if (!JSDOM) throw new Error("jsdom unavailable");
  const html = fs.readFileSync(path.join(EXT, "gallery.html"), "utf8");
  const dom = new JSDOM(html, { runScripts: "outside-only", pretendToBeVisual: true, url: "chrome-extension://hubtest/gallery.html" });
  const win = dom.window;

  const calls = { vault: [], downloads: [], executeScript: [], tabsUpdate: [], tabsCreate: [], messages: [], errors: [] };
  const storage = makeStorage(opts.storage);
  const tab = opts.tab || { id: 7, url: "https://example.com/page", title: "Example page", active: true };
  const tabsList = Array.isArray(opts.tabs) && opts.tabs.length ? opts.tabs : [tab];
  const ownedProducts = new Set(Array.isArray(opts.owned) ? opts.owned : []);

  const defaultVault = (p, method, body) => {
    if (p === "/health") return { status: 200, body: { status: "ok" } };
    if (p === "/v1/entitlements") return { status: 200, body: { owned: [...ownedProducts] } };
    if (p === "/v1/entitlements/grant-local") {
      const id = body && body.product_id;
      if (id) ownedProducts.add(id);
      return { status: 200, body: { ok: true, owned: [...ownedProducts] } };
    }
    if (p === "/v1/quickask/providers") return { status: 200, body: { providers: [{ provider: "openai", default_model: "m1" }] } };
    if (p === "/v1/quickask/prefs") {
      return {
        status: 200,
        body: {
          prefs: {
            route_mode: "fixed",
            fixed_provider: "openai",
            fixed_model_id: "m1",
            content_route: false,
            phase_routing: false,
          },
        },
      };
    }
    if (p === "/v1/chat/history") return { status: 200, body: { activeChatId: null, buckets: [], archived: [] } };
    if (p.startsWith("/v1/chat/history/")) return { status: 200, body: { chat: {} } };
    if (p === "/v1/chat/ui") return { status: 200, body: { prefs: { show_thinking: true } } };
    if (p === "/v1/quickask/ask") return { status: 200, body: { ok: true, content: "Hello **world**" } };
    if (p === "/v1/rotator/ask") return { status: 200, body: { ok: true, content: "Auto **hop**", hop: { provider: "groq", model_id: "x" } } };
    return { status: 404, body: {} };
  };

  win.fetch = async (url, init) => {
    const p = String(url).replace(/^https?:\/\/[^/]+/, "");
    const method = (init && init.method) || "GET";
    const body = init && init.body ? JSON.parse(init.body) : null;
    calls.vault.push({ path: p, method, body, headers: (init && init.headers) || {} });
    const out = (opts.vault || defaultVault)(p, method, body, defaultVault);
    if (out instanceof Error) throw out;
    return {
      status: out.status,
      ok: out.status >= 200 && out.status < 300,
      json: async () => out.body || {},
      text: async () => (out.text != null ? out.text : JSON.stringify(out.body || {})),
      // Media fetches (Collected zip): bytes of `text`, or a 1-byte stand-in.
      blob: async () => {
        const bytes = new TextEncoder().encode(out.text != null ? out.text : "x");
        return { size: bytes.length, type: "", arrayBuffer: async () => bytes.buffer };
      },
    };
  };

  const extract = opts.extract || { pageUrl: tab.url, pageTitle: tab.title, links: [], media: [] };
  win.chrome = {
    // chrome.runtime.sendMessage to the service worker; opts.runtimeMessage answers it
    runtime: {
      id: "hubtest",
      lastError: null,
      getURL: (p) => `chrome-extension://hubtest/${String(p || "").replace(/^\//, "")}`,
      sendMessage: async (msg) => (calls.messages.push(msg), opts.runtimeMessage ? opts.runtimeMessage(msg) : undefined),
    },
    storage: { local: storage, onChanged: { addListener() {} } },
    tabs: {
      query: async () => tabsList.map((t) => ({ ...t })),
      get: async (id) => {
        const found = tabsList.find((t) => Number(t.id) === Number(id)) || tab;
        return { ...found, status: "complete" };
      },
      sendMessage: async () => ({ ok: true }),
      update: async (id, props) => void calls.tabsUpdate.push({ id, props }),
      create: async (o) => {
        calls.tabsCreate.push(o && o.url);
        return { id: 99, url: o && o.url };
      },
    },
    scripting: {
      executeScript: async (o) => {
        calls.executeScript.push({ files: o.files || null, fn: o.args ? o.args[0] : o.func ? "func" : null, args: o.args ? o.args[1] : null });
        if (o.files) return [];
        if (o.args) {
          const name = o.args[0];
          if (name === "pcHubExtractPage") return [{ result: extract }];
          if (name === "pcHubFindPagination") return [{ result: { hasNext: false } }];
          return [{ result: { ok: true } }];
        }
        return [{ result: opts.scan || { pageUrl: tab.url, pageTitle: tab.title, items: [] } }];
      },
    },
    downloads: {
      download: async (o) => {
        calls.downloads.push(o);
        return calls.downloads.length;
      },
      onChanged: { addListener() {}, removeListener() {} },
    },
    bookmarks: { getTree: (cb) => cb(opts.bookmarks || []) },
  };
  win.URL.createObjectURL = () => "blob:hubtest/1";
  win.URL.revokeObjectURL = () => {};
  win.confirm = () => true;
  win.alert = () => {};
  if (!win.crypto || !win.crypto.randomUUID) {
    Object.defineProperty(win, "crypto", { value: { randomUUID: () => "00000000-0000-4000-8000-000000000000" }, configurable: true });
  }
  win.addEventListener("error", (e) => calls.errors.push(String(e.message || e.error)));
  win.addEventListener("unhandledrejection", (e) => calls.errors.push("unhandledrejection: " + String(e.reason)));

  // Same order as the <script src> tags in gallery.html, as classic scripts sharing one global scope.
  const ctx = dom.getInternalVMContext();
  const srcs = Array.from(win.document.querySelectorAll("script[src]"), (s) => s.getAttribute("src"));
  for (const src of srcs) {
    const code = fs.readFileSync(path.join(EXT, src), "utf8");
    new vm.Script(code, { filename: src }).runInContext(ctx);
  }
  await flush(10);

  const $ = (id) => win.document.getElementById(id);
  const click = async (idOrEl, rounds) => {
    const el = typeof idOrEl === "string" ? $(idOrEl) : idOrEl;
    if (!el) throw new Error("no element " + idOrEl);
    el.dispatchEvent(new win.MouseEvent("click", { bubbles: true, cancelable: true }));
    await flush(rounds);
  };
  return { dom, win, $, click, flush, calls, storage, srcs, close: () => win.close() };
}

module.exports = { boot, flush, loadJsdom, makeStorage, EXT };
