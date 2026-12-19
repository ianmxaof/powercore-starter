// Stubbed-chrome smoke of the side panel's Vincent / Gallery / Collected / Tools / Hub tabs.
// Needs jsdom (not a repo dependency): PC_HUB_JSDOM_DIR=<dir with node_modules/jsdom> node --test tests/hub-ui-smoke.test.js
const test = require("node:test");
const assert = require("node:assert/strict");
const { boot, loadJsdom } = require("./helpers/hub-harness.js");

// The quota-failure tests make a stubbed chrome.storage.set reject on purpose; the rejection is expected.
process.on("unhandledRejection", (e) => {
  if (!/QUOTA_BYTES/.test(String(e))) throw e;
});

const skip = loadJsdom() ? false : "jsdom not installed (set PC_HUB_JSDOM_DIR)";
const T = (name, fn) => test(name, { skip }, fn);

// The importer really waits ~220 ms between Vault calls, so poll instead of guessing a delay.
async function until(h, fn, ms = 3000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (fn()) return;
    await h.flush(2);
  }
  throw new Error("timed out waiting for condition");
}

async function typeAndSend(h, text) {
  const box = h.$("qaMessage");
  box.value = text;
  box.dispatchEvent(new h.win.Event("input", { bubbles: true }));
  const replies = () => h.$("qaTranscript").querySelectorAll(".pc-ask-turn--assistant").length;
  const repliesBefore = replies();
  await h.click("qaAskBtn", 12);
  // The send reads the tab before the pending reply renders, so an idle-looking composer right after
  // the click is not "done". Wait for this send's reply turn, then for stream/typewriter to finish.
  await until(h, () => replies() > repliesBefore, 12000);
  await until(
    h,
    () =>
      !h.$("qaAskBtn").disabled &&
      !h.$("qaTranscript").querySelector(".pc-ask-turn--pending"),
    12000
  );
}

// ---------------------------------------------------------------- Vincent (Ask) tab
T("Vincent: boots on the Ask tab, Vault online -> composer with provider, 4 empty-state chips, no script errors", async () => {
  const h = await boot();
  assert.equal(h.$("view-ask").classList.contains("active"), true);
  assert.equal(h.$("qaProvider").disabled, false);
  assert.equal(h.$("qaProvider").value, "openai");
  assert.ok([...h.$("qaProvider").options].some((o) => o.value === "__auto__"), "Auto option present");
  assert.equal(h.win.document.querySelectorAll(".pc-ask-chip").length, 4);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Vincent: browser-tab dropdown lists All + open tabs; selection syncs header focus icon", async () => {
  const h = await boot({
    tabs: [
      { id: 7, url: "https://example.com/a", title: "Alpha page", active: true },
      { id: 8, url: "https://example.com/b", title: "Beta page", active: false },
      { id: 9, url: "https://example.com/c", title: "Gamma page", active: false },
    ],
  });
  await until(h, () => h.$("qaBrowserCtx") && h.$("qaBrowserCtx").options.length >= 4);
  assert.equal(h.$("qaBrowserTabs"), null, "no browser-tab strip above composer");
  const sel = h.$("qaBrowserCtx");
  assert.ok([...sel.options].some((o) => o.value === "__all__"), "All tabs option");
  assert.ok([...sel.options].some((o) => o.value === "__current__"), "Current tab option");
  assert.ok([...sel.options].some((o) => o.value === "8"), "Beta tab option");

  sel.value = "__all__";
  sel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(4);
  assert.ok(h.$("qaTabFocusBtn").classList.contains("pc-tab-focus--all"), "All → header all");

  sel.value = "8";
  sel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(4);
  assert.ok(h.$("qaTabFocusBtn").classList.contains("pc-tab-focus--current"), "specific tab → header current");
  assert.equal(sel.value, "8");

  sel.value = "__none__";
  sel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(4);
  assert.ok(h.$("qaTabFocusBtn").classList.contains("pc-tab-focus--none"), "None → header none");

  // Top Vincent chat rail: wheel must not throw (dozen-visible paging).
  h.$("qaOpenTabs").dispatchEvent(new h.win.WheelEvent("wheel", { bubbles: true, cancelable: true, deltaY: 80 }));
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Vincent Auto: selecting Auto persists content_route and ask hits /v1/rotator/ask", async () => {
  const puts = [];
  const h = await boot({
    vault: (p, m, b, d) => {
      if (p === "/v1/quickask/prefs" && m === "PUT") {
        puts.push(b);
        return { status: 200, body: { prefs: { ...b } } };
      }
      if (p === "/v1/rotator/ask") {
        return {
          status: 200,
          body: {
            ok: true,
            content: "Auto **hop**",
            mode: "auto",
            hop: { provider: "featherless", model_id: "example-org/Qwen3-27B-Instruct" },
          },
        };
      }
      return d(p, m, b);
    },
  });
  const sel = h.$("qaProvider");
  sel.value = "__auto__";
  sel.dispatchEvent(new h.win.Event("change"));
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(puts.length >= 1, "prefs PUT on Auto change");
  const patch = puts[puts.length - 1];
  assert.equal(patch.route_mode, "auto");
  assert.equal(patch.content_route, true);
  assert.equal(patch.phase_routing, true);
  await typeAndSend(h, "say hi via auto");
  const rot = h.calls.vault.find((c) => c.path === "/v1/rotator/ask");
  assert.ok(rot, "Auto ask uses rotator");
  assert.equal(rot.body.route_override.route_mode, "auto");
  assert.match(h.$("qaTranscript").textContent, /Auto hop/);
  const autoOpt = [...sel.options].find((o) => o.value === "__auto__");
  assert.ok(autoOpt, "Auto option still present");
  assert.match(autoOpt.textContent, /^Auto · featherless\//, "dropdown shows last Auto hop");
  assert.equal(sel.value, "__auto__", "still on Auto route");
  h.close();
});

T("Vincent: a chat turn renders the reply as safe markdown and persists the chat (source hub)", async () => {
  const h = await boot({
    vault: (p, m, b, d) => (p === "/v1/quickask/ask" ? { status: 200, body: { ok: true, content: "Hello **world** <img src=x onerror=alert(1)>" } } : d(p, m, b)),
  });
  await typeAndSend(h, "say hi");
  const t = h.$("qaTranscript");
  assert.match(t.textContent, /Hello world/);
  assert.equal(t.querySelector("strong").textContent, "world");
  assert.equal(t.querySelector("img"), null, "model HTML must stay escaped");
  const put = h.calls.vault.find((c) => c.method === "PUT" && c.path.startsWith("/v1/chat/history/"));
  assert.ok(put && put.body.source === "hub" && put.body.messages.length === 2);
  // Plain chat still gets URL/title (Hub side panel), but not a page-text extract.
  const ask = h.calls.vault.find((c) => c.path === "/v1/quickask/ask");
  assert.match(ask.body.messages.at(-1).content, /URL: https:\/\/example\.com\/page/);
  assert.doesNotMatch(ask.body.messages.at(-1).content, /Page text excerpt/);
  assert.equal(put.body.messages[0].content, "say hi", "persisted transcript stays clean");
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Vincent: summarize-this-page attaches active-tab URL + page text to the Vault ask (UI stays clean)", async () => {
  const extract = {
    pageUrl: "https://example.com/page",
    pageTitle: "Example page",
    links: [],
    media: [],
    text: "The article is about browser hub page awareness.",
  };
  const h = await boot({ extract });
  await typeAndSend(h, "Summarize what this page is about");
  const ask = h.calls.vault.find((c) => c.path === "/v1/quickask/ask");
  assert.ok(ask, "called Vault ask");
  const sent = ask.body.messages.at(-1).content;
  assert.match(sent, /Summarize what this page is about/);
  assert.match(sent, /URL: https:\/\/example\.com\/page/);
  assert.match(sent, /Page text excerpt/);
  assert.match(sent, /browser hub page awareness/);
  assert.match(h.$("qaTranscript").textContent, /Summarize what this page is about/);
  assert.doesNotMatch(h.$("qaTranscript").textContent, /Page text excerpt/, "context is API-only");
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Vincent: identifiers with underscores in a reply are not turned into italics (my_var_name)", async () => {
  const h = await boot();
  const html = h.win.pcHubRenderMarkdownSubset("Set my_var_name and MAX_PAGES_HARD, also _real italic_ and *this*.");
  assert.match(html, /my_var_name/);
  assert.match(html, /MAX_PAGES_HARD/);
  assert.doesNotMatch(html, /<em>var<\/em>/);
  assert.match(html, /<em>real italic<\/em>/);
  assert.match(html, /<em>this<\/em>/);
  h.close();
});

T("Vincent: markdown and bare https links render as safe clickable anchors", async () => {
  const h = await boot();
  const html = h.win.pcHubRenderMarkdownSubset(
    "See [docs](https://example.com/docs) and https://ok.example/x. Also [bad](javascript:alert(1))."
  );
  assert.match(html, /<a class="pc-md-link" href="https:\/\/example\.com\/docs"/);
  assert.match(html, /target="_blank"/);
  assert.match(html, /rel="noopener noreferrer"/);
  assert.match(html, /<a class="pc-md-link" href="https:\/\/ok\.example\/x"/);
  // Non-http schemes stay escaped plain text — never an href.
  assert.doesNotMatch(html, /href=["']javascript:/i);
  assert.match(html, /\[bad\]\(javascript:alert\(1\)\)/);
  h.close();
});

T("Vincent: markdown + bare https links become clickable anchors; javascript: is not", async () => {
  const h = await boot();
  const html = h.win.pcHubRenderMarkdownSubset(
    "Open [docs](https://example.com/a) or https://example.com/b. Bad [x](javascript:alert(1))."
  );
  assert.match(html, /<a class="pc-md-link" href="https:\/\/example\.com\/a"/);
  assert.match(html, /target="_blank"/);
  assert.match(html, /rel="noopener noreferrer"/);
  assert.match(html, /<a class="pc-md-link" href="https:\/\/example\.com\/b"/);
  assert.doesNotMatch(html, /href="javascript/i);
  h.close();
});

T("Vincent: numbered lists, quote coalesce, pipe tables, colored headings", async () => {
  const h = await boot();
  const html = h.win.pcHubRenderMarkdownSubset(
    [
      "# Fit",
      "## Options",
      "### Detail",
      "1. first",
      "2. second",
      "- bullet",
      "> q1",
      "> q2",
      "| A | B |",
      "| --- | --- |",
      "| 1 | [go](https://example.com/x) |",
    ].join("\n")
  );
  assert.match(html, /class="pc-md-h1"/);
  assert.match(html, /class="pc-md-h2"/);
  assert.match(html, /class="pc-md-h3"/);
  assert.match(html, /<ol class="pc-md-list">/);
  assert.match(html, /<ul class="pc-md-list">/);
  assert.match(html, /<blockquote class="pc-md-quote">/);
  assert.match(html, /q1<br>q2/);
  assert.match(html, /<table class="pc-md-table">/);
  assert.match(html, /<a class="pc-md-link" href="https:\/\/example\.com\/x"/);
  h.close();
});

T("Vincent: mermaid fences become a wrap with Live link (not a plain code block)", async () => {
  const h = await boot();
  const html = h.win.pcHubRenderMarkdownSubset(
    ["```mermaid", 'graph TD', '  a["/"] --> b["/learn"]', "```"].join("\n")
  );
  assert.match(html, /class="pc-md-mermaid-wrap"/);
  assert.match(html, /<pre class="pc-md-mermaid">/);
  assert.match(html, /Open in Mermaid Live/);
  assert.match(html, /href="https:\/\/mermaid\.live\/"/);
  assert.doesNotMatch(html, /pc-md-code-block/);
  assert.match(html, /a\[&quot;\/&quot;\]/);
  assert.equal(typeof h.win.pcHubEnhanceMermaid, "function");
  h.close();
});

const PAGE = { pageUrl: "https://example.com/page", pageTitle: "Example page", text: "Example page body text.", links: [{ href: "https://example.com/a", text: "A", external: false, offerish: false }, { href: "https://other.com/b", text: "B", external: true, offerish: true }], media: [] };
// A page JOB reads the tab with links/media; chip ranking passes maxLinks; chat page-context
// injects text-only (links:false, media:false, text:true) — none of those count as jobs.
const jobCalls = (h) =>
  h.calls.executeScript.filter((c) => {
    if (c.fn !== "pcHubExtractPage") return false;
    const a = c.args || {};
    if (a.maxLinks) return false; // empty-state chip signals
    if (a.text === true && a.links === false && a.media === false) return false; // ask page-context
    return true;
  }).length;
const askCalls = (h) => h.calls.vault.filter((c) => c.path === "/v1/quickask/ask").length;

T("Vincent: Vault offline -> offline composer with a clear chat error; no job runs on a plain question", async () => {
  const h = await boot({ vault: () => new Error("down"), extract: PAGE });
  assert.match(h.$("quickAskBody").textContent, /Vault service isn't running/);
  assert.equal(h.$("qaProvider").disabled, true);
  await typeAndSend(h, "what is the capital of France?");
  assert.match(h.$("qaTranscript").textContent, /Vault is offline/);
  assert.equal(h.$("qaTranscript").querySelector("[data-action='run-job']"), null);
  assert.equal(jobCalls(h), 0);
  h.close();
});

T("Vincent routing: a slash command runs the local job immediately (works with Vault offline)", async () => {
  const h = await boot({ vault: () => new Error("down"), extract: PAGE });
  await typeAndSend(h, "/scrape links on this page");
  assert.match(h.$("qaTranscript").textContent, /Page links/);
  assert.ok(h.calls.downloads.find((d) => /vincent-links/.test(d.filename)), "markdown download requested");
  assert.equal(jobCalls(h), 1);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Vincent routing: '/download images' runs the media job immediately with zero model calls (ruled regression case)", async () => {
  const media = { pageUrl: "https://example.com/page", pageTitle: "Example page", links: [], media: [{ type: "image", src: "https://example.com/a.png", ext: "png" }] };
  const h = await boot({ extract: media });
  h.win.pcHubFetchBlob = async () => new h.win.Blob([new Uint8Array([1, 2, 3])]); // the zip step fetches each file
  await typeAndSend(h, "/download images");
  await until(h, () => h.calls.downloads.length >= 1 && idle(h), 8000); // media jobs scroll ~1.4 s before reading
  assert.equal(askCalls(h), 0, "no model call");
  assert.ok(jobCalls(h) >= 1, "page job ran");
  assert.ok(h.calls.downloads.some((d) => /vincent-media-.*\.zip$/.test(d.filename)), "zip downloaded");
  assert.equal(h.$("qaTranscript").querySelector("[data-action='run-job']"), null);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Vincent routing: a job-looking sentence is chat + a 'Run on this tab' chip; nothing runs until it is clicked", async () => {
  const h = await boot({ extract: PAGE });
  await typeAndSend(h, "download all images on this page");
  assert.equal(askCalls(h), 1, "went to the model as chat");
  assert.equal(jobCalls(h), 0, "did NOT auto-run");
  assert.equal(h.calls.downloads.length, 0);
  const chip = h.$("qaTranscript").querySelector("[data-action='run-job']");
  assert.ok(chip, "suggestion chip shown under the reply");
  assert.equal(chip.textContent, "Run on this tab");

  await h.click(chip, 2);
  await until(h, () => jobCalls(h) >= 1, 6000); // media jobs scroll the page first (~1.4 s of real waits)
  assert.equal(jobCalls(h) >= 1, true, "runs after the click");
  assert.equal(askCalls(h), 1, "the click does not re-ask the model");
  assert.equal(h.$("qaTranscript").querySelector("[data-action='run-job']"), null, "one run per suggestion");
  h.close();
});

T("Vincent routing: offline, a job-looking sentence gets the offline error AND the 'Run on this tab' chip", async () => {
  const h = await boot({ vault: () => new Error("down"), extract: PAGE });
  await typeAndSend(h, "Scrape all offer links on this page as markdown");
  assert.match(h.$("qaTranscript").textContent, /Vault is offline/);
  assert.equal(jobCalls(h), 0);
  await h.click(h.$("qaTranscript").querySelector("[data-action='run-job']"), 14);
  assert.match(h.$("qaTranscript").textContent, /Page links/);
  h.close();
});

// Chips are a random sample of the catalog, so the test pins the label instead of hoping one shows up.
const JOB_CHIP = "Export this page's links as markdown"; // catalog "browser" chip, single-page links job
const idle = (h) => !h.$("qaTranscript").textContent.includes("Working on this tab");

T("Vincent routing: rendered chips are flagged as job chips exactly when they are catalog 'browser' chips", async () => {
  const BROWSER = new Set([
    "Scrape all offer links on this page as markdown", "Collect every image on this page and zip them", "Grab all webm videos on this tab and zip them",
    "List every link on this page as markdown", "Pull all offer URLs from pages 1–4", "Export this page's links as markdown",
  ]);
  const h = await boot({ extract: PAGE });
  for (let i = 0; i < 6; i++) {
    for (const chip of h.win.document.querySelectorAll(".pc-ask-chip")) {
      const label = chip.getAttribute("data-suggestion");
      if (/^Summarize this /.test(label)) continue; // tab-signal "general" chip
      // tab-signal job chips are generated from the page (Scrape the N offer links…, Zip the N …, List the N links…)
      const signalJob = /^(Scrape|Zip|List) (the \d+|links across)/.test(label);
      assert.equal(chip.getAttribute("data-job") === "1", BROWSER.has(label) || signalJob, label);
    }
    await h.click("qaNewChatBtn", 4); // re-roll the sample
  }
  h.close();
});

T("Vincent routing: a 'browser' chip sent unedited runs the job (no model call)", async () => {
  const h = await boot({ extract: PAGE });
  h.win.pcHubFillAskComposer(JOB_CHIP, true); // exactly what clicking a job chip does
  assert.equal(h.$("qaMessage").value, JOB_CHIP);
  await h.click("qaAskBtn", 2);
  await until(h, () => jobCalls(h) >= 1 && idle(h), 6000);
  assert.equal(askCalls(h), 0, "no model call for a chip job");
  assert.match(h.$("qaTranscript").textContent, /Page links/);
  h.close();
});

T("Vincent routing: edited chip text, or chip text typed fresh, is chat - never a job", async () => {
  const h = await boot({ extract: PAGE });
  h.win.pcHubFillAskComposer(JOB_CHIP, true);
  h.$("qaMessage").value = JOB_CHIP + " please";
  await h.click("qaAskBtn", 12);
  assert.equal(jobCalls(h), 0, "edited chip text is chat, not a job");
  assert.equal(askCalls(h), 1);
  // A send while the first reply streams is dropped as busy.
  await until(h, () => !h.$("qaAskBtn").disabled && !h.$("qaTranscript").querySelector(".pc-ask-turn--pending"), 12000);

  h.$("qaMessage").value = JOB_CHIP; // typed by hand: the chip flag was consumed by the previous send
  await h.click("qaAskBtn", 12);
  await until(h, () => askCalls(h) >= 2, 6000);
  assert.equal(jobCalls(h), 0, "no chip flag -> chat (plus a Run on this tab suggestion)");
  assert.equal(askCalls(h), 2);
  h.close();
});

T("Vincent routing regression: 10 ordinary prompts -> 10 chat turns, 0 page jobs, 0 downloads, 0 suggestion chips", async () => {
  const h = await boot({ extract: PAGE });
  const prompts = [
    "how do I download images in python?", "list the pros and cons of this page", "get me a summary of this page",
    "what is the best way to export a pandas dataframe to markdown", "can you explain how links work in markdown",
    "extract the key points from this page", "give me the links to the docs for react",
    "write a script that will scrape pages with requests", "Summarize what this page is about", "Explain this error message in plain English",
  ];
  for (const p of prompts) await typeAndSend(h, p);
  assert.equal(askCalls(h), 10);
  assert.equal(jobCalls(h), 0);
  assert.equal(h.calls.downloads.length, 0);
  assert.equal(h.$("qaTranscript").querySelectorAll("[data-action='run-job']").length, 0);
  h.close();
});

T("Vincent: a half-typed message survives the Vault re-check on Ask/Hub tab switches (offline, then online upgrade)", async () => {
  let up = false;
  const h = await boot({ vault: (p, m, b, d) => (up ? d(p, m, b) : new Error("down")) });
  h.$("qaMessage").value = "half-typed thought";
  await h.click("navHub", 14);
  await h.click("navAsk", 14);
  assert.equal(h.$("qaMessage").value, "half-typed thought", "offline re-render keeps the draft");

  up = true; // Vault comes back: the offline composer is upgraded to the live one
  await h.click("navHub", 16);
  await h.click("navAsk", 16);
  assert.equal(h.$("qaProvider").disabled, false, "composer upgraded");
  assert.equal(h.$("qaMessage").value, "half-typed thought", "upgrade keeps the draft");
  h.close();
});

T("Vincent: New chat clears the transcript back to chips", async () => {
  const h = await boot();
  await typeAndSend(h, "hello");
  assert.ok(h.$("qaTranscript").querySelector(".pc-ask-turn--user"));
  await h.click("qaNewChatBtn");
  assert.equal(h.$("qaTranscript").querySelector(".pc-ask-turn--user"), null);
  assert.ok(h.$("qaTranscript").querySelector(".pc-ask-chip"));
  h.close();
});

// ---------------------------------------------------------------- Gallery / Collected tabs
const SCAN = { pageUrl: "https://example.com/page", pageTitle: "Example page", items: [
  { type: "image", src: "https://example.com/a.png" },
  { type: "video", src: "https://example.com/b.webm" },
] };

T("Gallery: Scan this tab lists tiles; Collect stores them; Collected shows + Remove deletes", async () => {
  const h = await boot({ scan: SCAN });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  assert.match(h.$("galleryStatus").textContent, /2 item\(s\) found/);
  const tiles = h.$("galleryGrid").querySelectorAll(".pc-tile");
  assert.equal(tiles.length, 2);

  await h.click(tiles[0].querySelector("button"));
  await h.click(tiles[1].querySelector("button"));
  assert.equal(h.storage.data.pcHubCollected.length, 2);

  await h.click("navCollected", 12);
  assert.equal(h.$("collectedGrid").querySelectorAll(".pc-tile").length, 2);
  await h.click(Array.from(h.$("collectedGrid").querySelectorAll("button")).find((b) => b.textContent === "Remove"), 12);
  assert.equal(h.storage.data.pcHubCollected.length, 1);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Gallery: Resolve full-size swaps thumbs for their linked page's og:image; Apply saves a URL rule", async () => {
  const scan = { pageUrl: "https://example.com/page", pageTitle: "Example page",
    items: [
      { type: "image", src: "https://example.com/thumbs/1.jpg", detailPageUrl: "https://example.com/post/1" },
      { type: "image", src: "https://example.com/thumbs/2.jpg", detailPageUrl: "https://example.com/post/2" },
    ],
    suggestions: [{ label: "Replace /thumb/ or /thumbs/ with /images/", mode: "regex", replaceFrom: "\\/thumbs?\\/", replaceTo: "/images/" }] };
  const h = await boot({
    scan,
    vault: (p, m, b, dflt) =>
      p === "/post/1" ? { status: 200, text: '<meta property="og:image" content="https://cdn.example.com/full1.jpg">' }
      : p === "/post/2" ? { status: 404, body: {} }
      : dflt(p, m, b),
  });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  const btn = h.$("btnResolveFull");
  assert.equal(btn.hidden, false);
  assert.match(btn.textContent, /2 linked pages/);
  await h.click(btn, 12);
  const srcs = Array.from(h.$("galleryGrid").querySelectorAll(".pc-tile img"), (i) => i.getAttribute("src"));
  assert.deepEqual(srcs, ["https://cdn.example.com/full1.jpg", "https://example.com/thumbs/2.jpg"]);
  assert.match(h.$("galleryStatus").textContent, /1 upgraded/);
  assert.equal(btn.hidden, true, "nothing left to resolve");

  const apply = h.$("galleryRuleSuggestions").querySelector("button");
  assert.match(apply.textContent, /thumbs/);
  await h.click(apply, 12);
  assert.deepEqual(h.storage.data.pcHubUrlRules.map((r) => r.domain), ["example.com"]);
  assert.equal(h.$("urlRulesList").children.length, 1);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Gallery: Resolve skips a default og:image that many linked pages share", async () => {
  const items = [1, 2, 3].map((n) => ({ type: "image", src: `https://example.com/t/${n}.jpg`, detailPageUrl: `https://example.com/post/${n}` }));
  const h = await boot({
    scan: { pageUrl: "https://example.com/page", items, suggestions: [] },
    vault: (p, m, b, dflt) =>
      p.startsWith("/post/") ? { status: 200, text: '<meta property="og:image" content="https://example.com/logo.png">' } : dflt(p, m, b),
  });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  await h.click("btnResolveFull", 12);
  const srcs = Array.from(h.$("galleryGrid").querySelectorAll(".pc-tile img"), (i) => i.getAttribute("src"));
  assert.deepEqual(srcs, items.map((i) => i.src));
  assert.match(h.$("galleryStatus").textContent, /0 upgraded/);
  h.close();
});

T("Gallery: an unscriptable subframe falls back to a top-frame scan instead of failing", async () => {
  const h = await boot({ scan: SCAN });
  const orig = h.win.chrome.scripting.executeScript;
  h.win.chrome.scripting.executeScript = async (o) => {
    if (o.target.allFrames) throw new Error("Frame with ID 12 is showing error page");
    return orig(o);
  };
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  assert.match(h.$("galleryStatus").textContent, /2 item\(s\) found.*top frame only/);
  assert.equal(h.$("galleryGrid").querySelectorAll(".pc-tile").length, 2);
  h.close();
});

T("Gallery: scanning a blocked page reports a readable failure", async () => {
  const h = await boot({ tab: { id: 3, url: "chrome://extensions", title: "x" } });
  h.win.chrome.scripting.executeScript = async () => { throw new Error("Cannot access a chrome:// URL"); };
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  assert.match(h.$("galleryStatus").textContent, /Scan failed: Cannot access a chrome:\/\/ URL/);
  h.close();
});

T("Collected: one failed storage write does not wedge later Collect/Remove clicks", async () => {
  const h = await boot({ scan: SCAN });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  const tiles = h.$("galleryGrid").querySelectorAll(".pc-tile");
  h.storage.hooks.failNextSet = true;
  await h.click(tiles[0].querySelector("button"), 12); // this write is rejected (quota)
  assert.equal(tiles[0].querySelector("button").textContent, "Failed", "must not claim 'Added' for a failed write");
  await h.click(tiles[1].querySelector("button"), 12); // must still be stored
  assert.equal(tiles[1].querySelector("button").textContent, "Added");
  const stored = (h.storage.data.pcHubCollected || []).map((i) => i.src);
  assert.deepEqual(stored, ["https://example.com/b.webm"]);
  h.close();
});

// ---------------------------------------------------------------- Tools tab
T("Tools: toggling a setting persists to pcHubSettings; a failed write does not wedge later ones", async () => {
  const h = await boot();
  await h.click("navTools");
  const box = h.$("setConvertPngDefault");
  box.checked = true;
  box.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush();
  assert.equal(h.storage.data.pcHubSettings.convertToPngDefault, true);

  h.storage.hooks.failNextSet = true;
  const save = h.$("setUseSaveAsPrompt");
  save.checked = true;
  save.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush();
  box.checked = false;
  box.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush();
  assert.equal(h.storage.data.pcHubSettings.convertToPngDefault, false, "a later setting write must still land");
  h.close();
});

// ---------------------------------------------------------------- Hub tab
T("Hub: Vault strip goes online; every Vault call carries the pairing token", async () => {
  const h = await boot({ storage: { pcHubVaultPair: "tok-paired" } });
  await h.click("navHub", 14);
  assert.equal(h.$("vaultStatusText").textContent, "Vault connected");
  assert.equal(h.$("btnVaultPair").hidden, true);
  assert.ok(h.calls.vault.every((c) => c.headers["X-PowerCore-Pair"] === "tok-paired"), "every Vault call carries the pairing token");
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Hub: an unpaired Hub shows Connect to Vault; Allow in Vault stores the token", async () => {
  const pairVault = (p, m, b, d) => {
    if (p === "/v1/bridge/pair/request") return { status: 200, body: { request_id: "req-1", code: "482913" } };
    if (p === "/v1/bridge/pair/status/req-1") return { status: 200, body: { state: "approved", token: "tok-new" } };
    return d(p, m, b);
  };
  const h = await boot({ vault: pairVault });
  await h.click("navHub", 14);
  assert.equal(h.$("vaultStatusText").textContent, "Vault is running — connect this browser");
  assert.equal(h.$("btnVaultPair").hidden, false);
  h.$("btnVaultPair").click();
  await h.flush(4);
  assert.match(h.$("vaultStatusText").textContent, /click Allow \(code 482913\)/);
  await new Promise((r) => setTimeout(r, 1700)); // one status poll
  await h.flush(14);
  assert.equal(h.storage.data.pcHubVaultPair, "tok-new");
  assert.equal(h.$("vaultStatusText").textContent, "Vault connected");
  assert.equal(h.$("btnVaultPair").hidden, true);
  h.close();
});

T("Hub: Deny in Vault leaves the Hub unpaired with a plain retry message", async () => {
  const h = await boot({
    vault: (p, m, b, d) =>
      p === "/v1/bridge/pair/request" ? { status: 200, body: { request_id: "req-2", code: "111222" } }
        : p === "/v1/bridge/pair/status/req-2" ? { status: 200, body: { state: "denied" } }
        : d(p, m, b),
  });
  await h.click("navHub", 14);
  h.$("btnVaultPair").click();
  await new Promise((r) => setTimeout(r, 1700));
  await h.flush(10);
  assert.equal(h.storage.data.pcHubVaultPair, undefined);
  assert.equal(h.$("vaultStatusText").textContent, "Vault said no. Click Connect to Vault to try again.");
  assert.equal(h.$("btnVaultPair").hidden, false);
  h.close();
});

T("Hub: Vault offline shows 'Vault not connected'", async () => {
  const h = await boot({ vault: () => new Error("down") });
  await h.click("navHub", 14);
  assert.equal(h.$("vaultStatusText").textContent, "Vault not connected");
  h.close();
});

// ---------------------------------------------------------------- Tile selection (Gallery + Collected)
const SCAN3 = { pageUrl: "https://example.com/page", pageTitle: "Example page", items: [
  { type: "image", src: "https://example.com/1.png" },
  { type: "image", src: "https://example.com/2.png" },
  { type: "video", src: "https://example.com/3.webm" },
] };

const tilesOf = (h, gridId) => Array.from(h.$(gridId).querySelectorAll(".pc-tile"));
const selectedIdx = (h, gridId) => tilesOf(h, gridId).map((t, i) => (t.classList.contains("is-selected") ? i : -1)).filter((i) => i >= 0);
async function clickTile(h, tile, mods = {}, rounds = 4) {
  const target = tile.querySelector("img, video") || tile;
  target.dispatchEvent(new h.win.MouseEvent("click", { bubbles: true, cancelable: true, ...mods }));
  await h.flush(rounds);
}
async function rightClickTile(h, tile) {
  tile.dispatchEvent(new h.win.MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 20, clientY: 20 }));
  await h.flush(4);
}
const menuItems = (h) => Array.from(h.$("pcTileMenu").querySelectorAll("[role=menuitem]"));
const menuItem = (h, re) => menuItems(h).find((b) => re.test(b.textContent));

T("Selection: clicking a tile's image selects it; click again deselects; the Collect pill does not select", async () => {
  const h = await boot({ scan: SCAN3 });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  const tiles = tilesOf(h, "galleryGrid");
  assert.equal(h.$("btnCollectSelected").disabled, true);

  await clickTile(h, tiles[1]);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), [1]);
  assert.equal(tiles[1].getAttribute("aria-selected"), "true");
  assert.match(h.$("gallerySelCount").textContent, /1 selected/);
  assert.equal(h.$("btnCollectSelected").disabled, false);

  await clickTile(h, tiles[1]);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), []);

  await h.click(tiles[0].querySelector(".pc-tile__collect"), 12);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), [], "pill click must not toggle selection");
  assert.equal(h.storage.data.pcHubCollected.length, 1);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Selection: Shift-click selects a range, Ctrl-click toggles one, Ctrl+A selects all, Escape clears", async () => {
  const h = await boot({ scan: SCAN3 });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  const tiles = tilesOf(h, "galleryGrid");
  await clickTile(h, tiles[0]);
  await clickTile(h, tiles[2], { shiftKey: true });
  assert.deepEqual(selectedIdx(h, "galleryGrid"), [0, 1, 2]);
  await clickTile(h, tiles[1], { ctrlKey: true });
  assert.deepEqual(selectedIdx(h, "galleryGrid"), [0, 2]);

  h.win.document.dispatchEvent(new h.win.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  await h.flush(2);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), []);
  h.win.document.dispatchEvent(new h.win.KeyboardEvent("keydown", { key: "a", ctrlKey: true, bubbles: true, cancelable: true }));
  await h.flush(2);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), [0, 1, 2]);
  h.close();
});

T("Gallery: Collect selected stores only the selection; Collect all stores the rest without duplicates", async () => {
  const h = await boot({ scan: SCAN3 });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  const tiles = tilesOf(h, "galleryGrid");
  await clickTile(h, tiles[0]);
  await clickTile(h, tiles[2], { ctrlKey: true });
  await h.click("btnCollectSelected", 12);
  assert.deepEqual(h.storage.data.pcHubCollected.map((i) => i.src), ["https://example.com/1.png", "https://example.com/3.webm"]);
  assert.match(h.$("galleryStatus").textContent, /Collected 2/);

  await h.click("btnCollectAll", 12);
  assert.deepEqual(h.storage.data.pcHubCollected.map((i) => i.src).sort(), SCAN3.items.map((i) => i.src).sort());
  assert.match(h.$("galleryStatus").textContent, /Collected 1.*2 already/);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Collected: Zip selected zips only the selection; Zip all zips everything; Remove selected deletes", async () => {
  const stored = SCAN3.items.map((i) => ({ ...i }));
  const h = await boot({
    storage: { pcHubCollected: stored },
    vault: (p, m, b, d) => (/^\/\d\.(png|webm)$/.test(p) ? { status: 200, text: "MEDIA" + p } : d(p, m, b)),
  });
  await h.click("navCollected", 12);
  const tiles = tilesOf(h, "collectedGrid");
  assert.equal(tiles.length, 3);
  assert.equal(h.$("btnZipSelected").disabled, true);

  await clickTile(h, tiles[1]);
  await h.click("btnZipSelected", 20);
  const mediaFetches = () => h.calls.vault.filter((c) => /^\/\d\./.test(c.path)).map((c) => c.path);
  assert.deepEqual(mediaFetches(), ["/2.png"]);
  assert.equal(h.calls.downloads.length, 1);
  assert.match(h.calls.downloads[0].filename, /\.zip$/);

  await h.click("btnDownloadAll", 20);
  assert.equal(mediaFetches().length, 4, "zip all fetched all 3 more");
  assert.equal(h.calls.downloads.length, 2);

  await h.click("btnRemoveSelected", 12);
  assert.deepEqual(h.storage.data.pcHubCollected.map((i) => i.src), ["https://example.com/1.png", "https://example.com/3.webm"]);
  assert.equal(tilesOf(h, "collectedGrid").length, 2);
  assert.deepEqual(selectedIdx(h, "collectedGrid"), []);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Context menu: right-click an unselected tile selects only it and offers selection actions; Escape closes", async () => {
  const h = await boot({ scan: SCAN3 });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  const tiles = tilesOf(h, "galleryGrid");
  await clickTile(h, tiles[0]);
  await rightClickTile(h, tiles[2]);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), [2], "right-click outside the selection re-targets it");
  assert.equal(h.$("pcTileMenu").hidden, false);
  assert.ok(menuItem(h, /Collect selected \(1\)/));
  assert.ok(menuItem(h, /Collect all \(3\)/));
  assert.ok(menuItem(h, /^Select all$/));
  assert.ok(menuItem(h, /^Deselect all$/));
  // One of three selected → both Select all and Deselect all are available.
  assert.equal(menuItem(h, /^Select all$/).disabled, false);
  assert.equal(menuItem(h, /^Deselect all$/).disabled, false);

  await h.click(menuItem(h, /Collect all/), 12);
  assert.equal(h.storage.data.pcHubCollected.length, 3);
  assert.equal(h.$("pcTileMenu").hidden, true, "menu closes after an action");

  // Right-click inside a multi-selection keeps it.
  await clickTile(h, tiles[0], { ctrlKey: true });
  await rightClickTile(h, tiles[0]);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), [0, 2]);
  h.win.document.dispatchEvent(new h.win.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  await h.flush(2);
  assert.equal(h.$("pcTileMenu").hidden, true);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), [0, 2], "Escape with the menu open only closes the menu");
  h.close();
});

T("Context menu (Collected): Zip selected / Zip all / Remove selected are offered", async () => {
  const h = await boot({ storage: { pcHubCollected: SCAN3.items.map((i) => ({ ...i })) } });
  await h.click("navCollected", 12);
  await rightClickTile(h, tilesOf(h, "collectedGrid")[0]);
  assert.ok(menuItem(h, /Zip selected \(1\)/));
  assert.ok(menuItem(h, /Zip all \(3\)/));
  assert.ok(menuItem(h, /Remove selected/));
  assert.ok(menuItem(h, /^Select all$/));
  assert.ok(menuItem(h, /^Deselect all$/));
  h.close();
});

T("Gallery: filter by video + Select all / Deselect all toggle; Collect skips URL-normalized duplicates", async () => {
  const h = await boot({
    scan: {
      pageUrl: "https://example.com/page",
      pageTitle: "Example page",
      items: [
        { type: "image", src: "https://example.com/1.png" },
        { type: "video", src: "https://example.com/3.webm" },
        { type: "video", src: "http://www.example.com/3.webm?utm_source=share" },
        { type: "article", src: "https://example.com/post/42" },
      ],
    },
  });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  // Scan merge already dropped the tracking-param twin before the panel sees it.
  assert.equal(tilesOf(h, "galleryGrid").length, 3);

  h.$("galleryFilter").value = "video";
  h.$("galleryFilter").dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(6);
  assert.equal(tilesOf(h, "galleryGrid").length, 1);
  assert.match(h.$("galleryStatus").textContent, /showing 1/);

  assert.equal(h.$("btnGallerySelectAll").textContent, "Select all");
  await h.click("btnGallerySelectAll", 4);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), [0]);
  assert.equal(h.$("btnGallerySelectAll").textContent, "Deselect all");
  await h.click("btnGallerySelectAll", 4);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), []);
  assert.equal(h.$("btnGallerySelectAll").textContent, "Select all");

  h.$("galleryFilter").value = "";
  h.$("galleryFilter").dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(6);
  await h.click("btnCollectAll", 12);
  assert.equal(h.storage.data.pcHubCollected.length, 3);

  // Same asset with tracking noise must not double-enter Collected.
  await h.win.addCollected({ type: "video", src: "https://example.com/3.webm?utm_campaign=x" });
  assert.equal(h.storage.data.pcHubCollected.length, 3);

  // Filter/sort controls are toolbar-only — not in the context menu.
  await rightClickTile(h, tilesOf(h, "galleryGrid")[0]);
  assert.equal(menuItems(h).some((b) => /Filter|Sort/i.test(b.textContent)), false);
  h.close();
});

// ---------------------------------------------------------------- Browse overlay (Gallery + Collected)
async function dblclickTile(h, tile, rounds = 6) {
  const target = tile.querySelector("img, video") || tile;
  // Mirror a real double-click: two clicks (detail 1 then 2) then dblclick.
  target.dispatchEvent(new h.win.MouseEvent("click", { bubbles: true, cancelable: true, detail: 1 }));
  target.dispatchEvent(new h.win.MouseEvent("click", { bubbles: true, cancelable: true, detail: 2 }));
  target.dispatchEvent(new h.win.MouseEvent("dblclick", { bubbles: true, cancelable: true, detail: 2 }));
  await h.flush(rounds);
}

T("Browse: double-click opens overlay; wheel and arrows step; Escape closes", async () => {
  const h = await boot({ scan: SCAN3 });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  const tiles = tilesOf(h, "galleryGrid");
  assert.equal(h.$("pcBrowse").hidden, true);

  await dblclickTile(h, tiles[0]);
  assert.equal(h.$("pcBrowse").hidden, false);
  assert.match(h.$("pcBrowseCounter").textContent, /^1 \/ 3$/);
  assert.equal(h.$("pcBrowseStage").querySelector("img").getAttribute("src"), "https://example.com/1.png");
  assert.equal(h.$("pcBrowseCollect").hidden, false);

  h.$("pcBrowse").dispatchEvent(new h.win.WheelEvent("wheel", { bubbles: true, cancelable: true, deltaY: 80 }));
  await h.flush(4);
  assert.match(h.$("pcBrowseCounter").textContent, /^2 \/ 3$/);
  assert.equal(h.$("pcBrowseStage").querySelector("img").getAttribute("src"), "https://example.com/2.png");

  h.win.document.dispatchEvent(new h.win.KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  await h.flush(4);
  assert.match(h.$("pcBrowseCounter").textContent, /^3 \/ 3$/);
  assert.ok(h.$("pcBrowseStage").querySelector("video"), "third item is the video");

  h.win.document.dispatchEvent(new h.win.KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true }));
  await h.flush(4);
  assert.match(h.$("pcBrowseCounter").textContent, /^2 \/ 3$/);

  h.win.document.dispatchEvent(new h.win.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  await h.flush(4);
  assert.equal(h.$("pcBrowse").hidden, true);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Browse: Enter opens when one tile is selected; Collect from viewer stores it", async () => {
  const h = await boot({ scan: SCAN3 });
  await h.click("navGallery");
  await h.click("btnScanTab", 12);
  const tiles = tilesOf(h, "galleryGrid");
  await clickTile(h, tiles[1]);
  assert.deepEqual(selectedIdx(h, "galleryGrid"), [1]);

  h.win.document.dispatchEvent(new h.win.KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await h.flush(6);
  assert.equal(h.$("pcBrowse").hidden, false);
  assert.match(h.$("pcBrowseCounter").textContent, /^2 \/ 3$/);
  assert.equal(h.$("pcBrowseStage").querySelector("img").getAttribute("src"), "https://example.com/2.png");

  await h.click("pcBrowseCollect", 12);
  assert.deepEqual(h.storage.data.pcHubCollected.map((i) => i.src), ["https://example.com/2.png"]);
  assert.match(h.$("pcBrowseCollect").textContent, /Added/);
  assert.match(h.$("galleryStatus").textContent, /Collected 1/);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Browse: Collected supports wheel/arrows like Gallery; Collect hidden; Open in new tab works", async () => {
  const h = await boot({ storage: { pcHubCollected: SCAN3.items.map((i) => ({ ...i })) } });
  await h.click("navCollected", 12);
  // Default Date-added (newest) puts the last-stored SCAN3 video first.
  await dblclickTile(h, tilesOf(h, "collectedGrid")[0]);
  assert.equal(h.$("pcBrowse").hidden, false);
  assert.equal(h.$("pcBrowseCollect").hidden, true);
  assert.match(h.$("pcBrowseCounter").textContent, /^1 \/ 3$/);
  assert.ok(h.$("pcBrowseStage").querySelector("video"), "newest item is the video");

  // Wheel over the stage (where a Collected video's controls sit) must still step.
  const stage = h.$("pcBrowseStage");
  stage.dispatchEvent(new h.win.WheelEvent("wheel", { bubbles: true, cancelable: true, deltaY: 80 }));
  await h.flush(4);
  assert.match(h.$("pcBrowseCounter").textContent, /^2 \/ 3$/);
  assert.ok(h.$("pcBrowseStage").querySelector("img"));

  h.win.document.dispatchEvent(new h.win.KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
  await h.flush(4);
  assert.match(h.$("pcBrowseCounter").textContent, /^3 \/ 3$/);
  assert.equal(h.$("pcBrowseStage").querySelector("img").getAttribute("src"), "https://example.com/1.png");

  await h.click("pcBrowseOpenTab", 4);
  assert.ok(h.calls.tabsCreate && h.calls.tabsCreate.some((u) => u === "https://example.com/1.png"));

  h.win.document.dispatchEvent(new h.win.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
  await h.flush(4);
  assert.equal(h.$("pcBrowse").hidden, true);
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

// ---------------------------------------------------------------- Collected source filter + pagination
T("Collected: source filter groups by page site (artbook.com); sort by source; pager slices the grid", async () => {
  const stored = [];
  for (let i = 0; i < 5; i++) {
    stored.push({
      type: "image",
      src: `https://cdn.example.net/artbook-${i}.jpg`,
      pageUrl: "https://www.artbook.com/a/album1",
      pageTitle: "Artbook album",
    });
  }
  for (let i = 0; i < 3; i++) {
    stored.push({
      type: "image",
      src: `https://cdn.example.net/x-${i}.jpg`,
      pageUrl: "https://x.com/user/status/1",
      pageTitle: "Tweet",
    });
  }
  // Extra filler so pagination kicks in after we shrink the page size.
  for (let i = 0; i < 20; i++) {
    stored.push({
      type: "image",
      src: `https://cdn.example.net/fill-${i}.jpg`,
      pageUrl: "https://news.ycombinator.com/item?id=1",
      pageTitle: "HN",
    });
  }

  const h = await boot({ storage: { pcHubCollected: stored } });
  await h.click("navCollected", 12);

  const sourceSel = h.$("collectedSource");
  const pageSizeSel = h.$("collectedPageSize");
  assert.ok(sourceSel, "source filter select exists");
  assert.ok(pageSizeSel, "per-page select exists");
  const sourceOpts = Array.from(sourceSel.options).map((o) => o.value);
  assert.ok(sourceOpts.includes("artbook.com"), "www.artbook.com collapses to artbook.com");
  assert.ok(sourceOpts.includes("x.com"));
  assert.ok(sourceOpts.includes("news.ycombinator.com"));

  // Default is 24 — 28 items fit on two pages; shrink to 12 so we get three pages.
  pageSizeSel.value = "12";
  pageSizeSel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(8);
  assert.equal(pageSizeSel.value, "12");
  assert.equal(h.storage.data.pcHubSettings.collectedPageSize, 12, "per-page choice is remembered");
  assert.equal(tilesOf(h, "collectedGrid").length, 12);
  assert.equal(h.$("collectedPager").hidden, false);
  assert.match(h.$("collectedPageInfo").textContent, /1\s*\/\s*3/);

  await h.click("collectedNextBtn", 6);
  assert.equal(tilesOf(h, "collectedGrid").length, 12);
  assert.match(h.$("collectedPageInfo").textContent, /2\s*\/\s*3/);

  // Bump to 48 — everything fits, pager hides, choice persists.
  pageSizeSel.value = "48";
  pageSizeSel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(8);
  assert.equal(tilesOf(h, "collectedGrid").length, 28);
  assert.equal(h.$("collectedPager").hidden, true);
  assert.equal(h.storage.data.pcHubSettings.collectedPageSize, 48);

  pageSizeSel.value = "12";
  pageSizeSel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(8);

  sourceSel.value = "artbook.com";
  sourceSel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(6);
  assert.equal(tilesOf(h, "collectedGrid").length, 5);
  assert.equal(h.$("collectedPager").hidden, true, "pager hides when one page fits");
  assert.match(h.$("collectedStatus").textContent, /5 of 28|artbook\.com/i);

  h.$("collectedSort").value = "source";
  h.$("collectedSort").dispatchEvent(new h.win.Event("change", { bubbles: true }));
  sourceSel.value = "";
  sourceSel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(6);
  const firstSrc = tilesOf(h, "collectedGrid")[0].dataset.src;
  assert.match(firstSrc, /artbook-/, "source sort puts artbook.com first alphabetically");

  sourceSel.value = "artbook.com";
  sourceSel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(6);
  await h.click("btnDownloadAll", 30);
  const mediaFetches = h.calls.vault.filter((c) => /artbook-/.test(c.path)).length;
  assert.equal(mediaFetches, 5, "zip all fetches every artbook item, not one page");
  assert.deepEqual(h.calls.errors, []);
  h.close();
});

T("Collected: Date added (newest) is default and puts latest collect on page 1", async () => {
  const stored = [
    { type: "image", src: "https://example.com/old.png", addedAt: 1_000 },
    { type: "image", src: "https://example.com/mid.png", addedAt: 2_000 },
    { type: "image", src: "https://example.com/new.png", addedAt: 3_000 },
  ];
  const h = await boot({ storage: { pcHubCollected: stored } });
  await h.click("navCollected", 12);

  const sortSel = h.$("collectedSort");
  assert.ok(sortSel, "sort select exists");
  assert.equal(sortSel.value, "addedAt", "default sort is Date added (newest)");
  const opts = Array.from(sortSel.options).map((o) => o.value);
  assert.ok(opts.includes("addedAt"), "Date added (newest) option exists");
  assert.ok(opts.includes("addedAtAsc"), "Date added (oldest) option exists");

  assert.equal(tilesOf(h, "collectedGrid")[0].dataset.src, "https://example.com/new.png");

  sortSel.value = "addedAtAsc";
  sortSel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(6);
  assert.equal(tilesOf(h, "collectedGrid")[0].dataset.src, "https://example.com/old.png");
  assert.equal(h.storage.data.pcHubSettings.collectedSort, "addedAtAsc", "sort choice is remembered");

  // Fresh Collect stamps addedAt and lands on page 1 under newest-first.
  sortSel.value = "addedAt";
  sortSel.dispatchEvent(new h.win.Event("change", { bubbles: true }));
  await h.flush(6);
  await h.win.addCollected({ type: "image", src: "https://example.com/brand-new.png" });
  await h.flush(8);
  await h.click("navCollected", 8);
  assert.equal(tilesOf(h, "collectedGrid")[0].dataset.src, "https://example.com/brand-new.png");
  const stamped = (h.storage.data.pcHubCollected || []).find((i) => i.src === "https://example.com/brand-new.png");
  assert.ok(Number(stamped && stamped.addedAt) > 3_000, "new collect gets an addedAt stamp");
  h.close();
});
