// Product tips: Windows notification (chrome.notifications) when allowed, in-panel card otherwise;
// the service worker opens the tip's link on click.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { loadJsdom, flush, EXT } = require("./helpers/hub-harness");

const TIP = { id: "tip1", title: "Try Rotator", body: "Auto failover across your keys.", url: "https://powercore.app/products/view/?slug=rotator", cta: "See it" };

function sessionStore() {
  const data = {};
  return {
    data,
    get: async (k) => (k in data ? { [k]: data[k] } : {}),
    set: async (o) => void Object.assign(data, o),
    remove: async (k) => void delete data[k],
  };
}

function bootTips({ notifications } = {}) {
  const JSDOM = loadJsdom();
  const dom = new JSDOM("<!doctype html><body></body>", { runScripts: "outside-only", url: "chrome-extension://hubtest/gallery.html" });
  const win = dom.window;
  const acks = [];
  const session = sessionStore();
  win.chrome = {
    runtime: { lastError: null, getURL: (p) => `chrome-extension://hubtest/${p}` },
    storage: { session },
  };
  if (notifications) win.chrome.notifications = notifications;
  win.pcHubVaultFetch = async (p, init) => {
    if (p === "/v1/upsell/toast/ack") acks.push(JSON.parse(init.body).action);
    return { ok: true, json: async () => ({ warmup_ms: 3_600_000 }) };
  };
  const code = fs.readFileSync(path.join(EXT, "upsell-toast.js"), "utf8");
  new vm.Script(code, { filename: "upsell-toast.js" }).runInContext(dom.getInternalVMContext());
  return { win, acks, session, panel: () => win.document.getElementById("pcUpsellToast") };
}

function fakeNotifications(level) {
  const created = [];
  const closed = [];
  return {
    created,
    fireClosed: (id, byUser) => closed.forEach((fn) => fn(id, byUser)),
    getPermissionLevel: (cb) => cb(level),
    create: (id, opts, cb) => (created.push({ id, opts }), cb && cb(id)),
    onClosed: { addListener: (fn) => closed.push(fn) },
  };
}

test("tip goes to a Windows notification when allowed", async () => {
  const n = fakeNotifications("granted");
  const t = bootTips({ notifications: n });
  await t.win.pcHubShowUpsellToast(TIP, 9000);
  await flush(5);
  assert.equal(n.created.length, 1);
  const { id, opts } = n.created[0];
  assert.equal(id, "pc-upsell:tip1");
  assert.equal(opts.title, "Try Rotator");
  assert.equal(opts.message, "Auto failover across your keys.");
  assert.equal(opts.iconUrl, "chrome-extension://hubtest/icons/icon128.png");
  assert.equal(t.session.data[id], TIP.url);
  assert.ok(!t.panel() || t.panel().hidden, "no in-panel card");
  assert.deepEqual(t.acks, ["shown"]);
  n.fireClosed(id, true);
  await flush(5);
  assert.deepEqual(t.acks, ["shown", "dismiss"]);
  t.win.close();
});

test("non-powercore links are never stored for click-through", async () => {
  const n = fakeNotifications("granted");
  const t = bootTips({ notifications: n });
  await t.win.pcHubShowUpsellToast({ ...TIP, url: "https://evil.example/x" }, 9000);
  assert.equal(t.session.data["pc-upsell:tip1"], "");
  t.win.close();
});

test("falls back to the in-panel card when notifications are blocked", async () => {
  const n = fakeNotifications("denied");
  const t = bootTips({ notifications: n });
  await t.win.pcHubShowUpsellToast(TIP, 9000);
  assert.equal(n.created.length, 0);
  assert.equal(t.panel().hidden, false);
  assert.match(t.panel().textContent, /Try Rotator/);
  t.win.close();
});

test("falls back to the in-panel card without the notifications API", async () => {
  const t = bootTips();
  await t.win.pcHubShowUpsellToast(TIP, 9000);
  assert.equal(t.panel().hidden, false);
  t.win.close();
});

test("service worker opens the tip link on click, ignores other notifications", async () => {
  const listeners = [];
  const opened = [];
  const cleared = [];
  const session = sessionStore();
  session.data["pc-upsell:tip1"] = TIP.url;
  const chrome = {
    sidePanel: { setPanelBehavior: () => Promise.resolve() },
    storage: { session },
    tabs: { create: async (o) => void opened.push(o.url) },
    notifications: { onClicked: { addListener: (fn) => listeners.push(fn) }, clear: (id) => cleared.push(id) },
  };
  const code = fs.readFileSync(path.join(EXT, "background.js"), "utf8");
  vm.runInNewContext(code, { chrome, String });
  assert.equal(listeners.length, 1);
  await listeners[0]("other:1");
  await listeners[0]("pc-upsell:tip1");
  assert.deepEqual(opened, [TIP.url]);
  assert.deepEqual(cleared, ["pc-upsell:tip1"]);
  assert.equal(session.data["pc-upsell:tip1"], undefined);
});
