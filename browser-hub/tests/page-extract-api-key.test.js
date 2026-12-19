// Unit tests for pcHubExtractApiKeyFromPage (needs jsdom).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

function loadJsdom() {
  const env = process.env.PC_HUB_JSDOM_DIR;
  if (env) {
    try {
      return require(path.join(env, "node_modules", "jsdom"));
    } catch (_) {
      /* fall through */
    }
  }
  try {
    return require("jsdom");
  } catch (_) {
    return null;
  }
}

const jsdom = loadJsdom();
const skip = jsdom ? false : "jsdom not installed (set PC_HUB_JSDOM_DIR)";

async function run() {
  if (skip) {
    console.log(`page-extract-api-key.test.js: skip (${skip})`);
    return;
  }
  const { JSDOM } = jsdom;
  const src = fs.readFileSync(path.join(__dirname, "..", "extension", "page-tools.js"), "utf8");
  const VT = "9bcc0123456789abcdef0123456789abcdef0123456789ab";
  const html = `<!doctype html><html><body>
    <h2>API KEY</h2>
    <div class="field">
      <label>API KEY</label>
      <input id="vt-key" type="text" value="${VT}" readonly />
    </div>
    <button data-clipboard-text="${VT}">Copy</button>
  </body></html>`;
  const dom = new JSDOM(html, { url: "https://www.virustotal.com/gui/user/apikey", runScripts: "outside-only" });
  const { window } = dom;
  window.CSS = window.CSS || {};
  if (typeof window.CSS.escape !== "function") {
    window.CSS.escape = (s) => String(s).replace(/[^a-zA-Z0-9_-]/g, "\\$&");
  }
  // page-tools expects document/window globals
  global.window = window;
  global.document = window.document;
  global.location = window.location;
  global.Element = window.Element;
  global.HTMLInputElement = window.HTMLInputElement;
  global.HTMLTextAreaElement = window.HTMLTextAreaElement;
  // eslint-disable-next-line no-eval
  window.eval(src);
  const hit = window.pcHubExtractApiKeyFromPage();
  assert.equal(hit.ok, true, JSON.stringify(hit));
  assert.equal(hit.value, VT);
  assert.ok(["input", "data_clipboard", "labeled_text"].includes(hit.source), hit.source);
  console.log("page-extract-api-key.test.js: ok");
}

run().catch((e) => {
  console.error(e);
  process.exit(1);
});
