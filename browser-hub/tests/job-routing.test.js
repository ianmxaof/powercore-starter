// Vincent routing policy: chat by default; a browser job runs only on an explicit signal (slash
// command or "browser" chip); a job-looking sentence is only ever *suggested* ("Run on this tab").
const test = require("node:test");
const assert = require("node:assert/strict");

require("../extension/vincent-agent.js"); // classic script: defines globals
const {
  pcHubJobIntent: intent,
  pcHubParseSlashJob: slash,
  pcHubParseBrowserJob: parseJob,
  pcHubFilterLinks: filterLinks,
  pcHubWantsPageContext: wantsPage,
  pcHubAttachPageContextToAskMessages: attachPage,
  pcHubPageDeixis: pageDeixis,
  pcHubAllowsPageBlindProceed: allowsBlind,
  pcHubPageBlindRecoveryNeeded: blindNeeded,
  pcHubPageBlindRecoveryChips: blindChips,
  pcHubPackMultiTabCapture: packMulti,
} = globalThis;

// The 10 ordinary prompts that used to be hijacked into a local scrape/download (review finding #1).
const NEVER_JOBS = [
  "how do I download images in python?",
  "list the pros and cons of this page",
  "get me a summary of this page",
  "what is the best way to export a pandas dataframe to markdown",
  "can you explain how links work in markdown",
  "extract the key points from this page",
  "give me the links to the docs for react",
  "write a script that will scrape pages with requests",
  "Summarize what this page is about",
  "Explain this error message in plain English",
];

test("regression: the 10 hijacked prompts are plain chat (no suggestion, so certainly no auto-run)", () => {
  for (const t of NEVER_JOBS) assert.equal(intent(t), "chat", t);
});

test("questions, code requests and summarise/explain asks are never jobs, even with a verb + noun + 'this page'", () => {
  for (const t of [
    "what are all the links on this page?",
    "why does this page have so many images?",
    "should I download all images on this page?",
    "write a function that downloads all images on this page",
    "python script to scrape every link on this page",
    "summarize the links on this page",
    "explain the images on this page",
    "list the pros and cons of the links on this tab",
    "download all images on this page?", // bare question mark, no polite opener
  ]) {
    assert.equal(intent(t), "chat", t);
  }
});

test("an imperative verb + an explicit page/tab target is only SUGGESTED (object noun not required)", () => {
  for (const t of [
    "scrape this page",
    "download this tab",
    "export this site",
    "download all images on this page",
    "Scrape all offer links on this page as markdown",
    "Collect every image on this page and zip them",
    "Grab all webm videos on this tab and zip them",
    "List every link on this page as markdown",
    "Pull all offer URLs from pages 1–4",
    "Export this page's links as markdown",
    "please scrape the links on this tab",
    "can you download all images on this page?",
  ]) {
    assert.equal(intent(t), "suggest", t);
  }
});

test("missing target, or no leading verb, stays chat; slash text is never a suggestion", () => {
  assert.equal(intent("download the images"), "chat"); // no page/tab target: use /download
  assert.equal(intent("I want all the images on this page"), "chat"); // not imperative
  assert.equal(intent(""), "chat");
  assert.equal(intent("/download images"), "chat");
});

test("slash commands: /scrape /download /export /zip run, with sensible defaults and passthrough args", () => {
  assert.deepEqual(slash("/download images"), { command: "download", jobText: "download images" });
  assert.deepEqual(slash("/scrape offer links pages 1-4"), { command: "scrape", jobText: "scrape offer links pages 1-4" });
  assert.equal(slash("/Export").command, "export");
  for (const bare of ["/scrape", "/download", "/export", "/zip"]) assert.ok(slash(bare).jobText.length > 5, bare);
  assert.equal(slash("/zip videos").jobText, "zip videos");
  for (const not of ["/foo bar", "/downloads x", "download images", "hello /scrape", ""]) assert.equal(slash(not), null, not);
});

test("every slash command parses into the job its name promises", () => {
  assert.equal(parseJob(slash("/download images").jobText).mode, "media");
  assert.equal(parseJob(slash("/download").jobText).mode, "media");
  assert.equal(parseJob(slash("/scrape").jobText).mode, "links");
  assert.equal(parseJob(slash("/export").jobText).mode, "links");
  assert.equal(parseJob(slash("/zip").jobText).mode, "media");
  assert.equal(parseJob(slash("/scrape offer links pages 1-4").jobText).maxPages, 4);
});

test("scrape github: hostFilter + keeps t.co wrappers whose label says github", () => {
  assert.equal(parseJob("scrape only github links").hostFilter, "github");
  assert.equal(parseJob("scrape links").hostFilter, null);
  const links = [
    { href: "https://x.com/home", text: "Home" },
    { href: "https://t.co/abc", text: "http:// github.com/langgenius/dify" },
    { href: "https://github.com/scrapy/scrapy", text: "scrapy" },
    { href: "https://t.co/xyz", text: "Peaky Blinders" },
  ];
  const out = filterLinks(links, false, "github");
  assert.equal(out.length, 2);
  assert.ok(out.some((l) => /langgenius/.test(l.text)));
  assert.ok(out.some((l) => /scrapy/.test(l.href)));
});

test("page-context: Hub default-on for tab asks; skip only clear off-tab", () => {
  for (const t of [
    "Summarize what this page is about",
    "What's the TL;DR of this tab?",
    "get me a summary of this page",
    "list the pros and cons of this page",
    "explain this article",
    "can you summarize this document and what could we do in powercore development operations if we got it?",
    "summarize this",
    "TL;DR this reddit thread",
    "what could we do in powercore if we got it?",
  ]) {
    assert.equal(wantsPage(t), true, t);
  }
  for (const t of ["say hi", "what is 2+2?", "Explain this error message in plain English", "how do I download images in python?"]) {
    assert.equal(wantsPage(t), false, t);
  }
});

test("Google Docs chrome shell detection", () => {
  const shell =
    "Request edit access Share Ask Gemini Document tabs Tab 1 Headings you add to the document will appear here. Turn on screen reader support";
  assert.equal(globalThis.pcHubLooksLikeDocsChromeShell(shell), true);
  assert.equal(globalThis.pcHubLooksLikeDocsChromeShell("Real exploit write-up body about rates."), false);
  assert.equal(
    globalThis.pcHubParseGoogleDocId(
      "https://docs.google.com/document/d/1WhlQi8xpq819kqTE2nXcZTAeCgQ5m-ic2pm_7IZVt7w/edit?tab=t.0"
    ),
    "1WhlQi8xpq819kqTE2nXcZTAeCgQ5m-ic2pm_7IZVt7w"
  );
});

test("attachPageContextToAskMessages appends URL/title/text onto the last user turn only", () => {
  const msgs = [
    { role: "user", content: "hi" },
    { role: "assistant", content: "hello" },
    { role: "user", content: "Summarize what this page is about" },
  ];
  const out = attachPage(
    msgs,
    {
      ok: true,
      injectable: true,
      pageUrl: "https://example.com/page",
      pageTitle: "Example page",
      text: "Hello from the page body.",
      withTextRequested: true,
    }
  );
  assert.equal(out[0].content, "hi");
  assert.equal(out[1].content, "hello");
  assert.match(out[2].content, /^Summarize what this page is about\n/);
  assert.match(out[2].content, /URL: https:\/\/example\.com\/page/);
  assert.match(out[2].content, /Title: Example page/);
  assert.match(out[2].content, /Hello from the page body/);
  assert.match(out[2].content, /Prefer this over asking the user for a URL/);
});

test("captureAllTabsContext reads every open tab body, not only the front tab", async () => {
  const prev = global.chrome;
  global.chrome = {
    tabs: {
      query: async () => [
        { id: 1, url: "https://a.example/", title: "Alpha", active: true },
        { id: 2, url: "https://b.example/", title: "Beta", active: false },
        { id: 3, url: "chrome://extensions", title: "Ext", active: false },
      ],
    },
    scripting: {
      executeScript: async (opts) => {
        if (opts.files) return [];
        const id = opts.target.tabId;
        return [
          {
            result: {
              text: id === 1 ? "alpha body" : "beta body",
              pageUrl: id === 1 ? "https://a.example/" : "https://b.example/",
              pageTitle: id === 1 ? "Alpha" : "Beta",
            },
          },
        ];
      },
    },
  };
  try {
    const ctx = await global.pcHubCaptureAllTabsContext({ withText: true });
    assert.equal(ctx.focusMode, "all");
    assert.equal(ctx.bodiesOk, 2);
    assert.match(ctx.allTabsList, /https:\/\/b\.example\//);
    assert.match(ctx.coverageLedger, /\[ok\] Alpha/);
    assert.match(ctx.coverageLedger, /\[ok\] Beta/);
    assert.match(ctx.coverageLedger, /\[not_injectable\] Ext/);
    assert.match(ctx.coverageSummary, /Read 2\/3 tabs/);
    assert.match(ctx.text, /alpha body/);
    assert.match(ctx.text, /beta body/);
  } finally {
    if (prev === undefined) delete global.chrome;
    else global.chrome = prev;
  }
});

test("attachPageContextToAskMessages all-tabs scope includes every tab body, not only the front tab", () => {
  const out = attachPage(
    [{ role: "user", content: "What is on these pages?" }],
    {
      ok: true,
      injectable: true,
      pageUrl: "https://example.com/front",
      pageTitle: "Front",
      allTabsList: "- Front | https://example.com/front  ← active\n- Other | https://example.com/other",
      coverageLedger:
        "- [ok] Front | https://example.com/front ← active\n- [ok] Other | https://example.com/other",
      coverageSummary: "Read 2/2 tabs (0 empty, 0 omitted, 0 not injectable)",
      bodiesOk: 2,
      text: "### Front\nfront body\n\n### Other\nother body",
      withTextRequested: true,
      focusMode: "all",
    }
  );
  assert.match(out[0].content, /every tab listed below, not only the front tab/);
  assert.match(out[0].content, /Tab coverage ledger/);
  assert.match(out[0].content, /\[ok\] Other/);
  assert.match(out[0].content, /other body/);
  assert.match(out[0].content, /Page text from each tab/);
  assert.doesNotMatch(out[0].content, /^URL: /m);
});

test("attachPageContextToAskMessages uses Attached banner for focusMode tabs", () => {
  const out = attachPage(
    [{ role: "user", content: "Compare these" }],
    {
      ok: true,
      injectable: true,
      pageUrl: "https://example.com/a",
      pageTitle: "A",
      allTabsList: "- A | https://example.com/a  ← primary\n- B | https://example.com/b",
      text: "### A\nbody a",
      withTextRequested: true,
      focusMode: "tabs",
    }
  );
  assert.match(out[0].content, /Attached browser tab\(s\)/);
  assert.match(out[0].content, /Tabs in this window:/);
  assert.match(out[0].content, /example\.com\/b/);
});

test("empty extract banner proposes Hub /scrape, not paste-a-snippet", () => {
  const out = attachPage(
    [{ role: "user", content: "can you see this tab? write the prompt" }],
    {
      ok: true,
      injectable: true,
      pageUrl: "https://chat.example.org/room",
      pageTitle: "AI CHATBOT",
      text: "",
      withTextRequested: true,
    }
  );
  assert.match(out[0].content, /could not extract/);
  assert.doesNotMatch(out[0].content, /\/capture/);
  assert.match(out[0].content, /\/scrape/);
  assert.doesNotMatch(out[0].content, /ask the user to paste/);
});

test("page-blind host gate: deixis + empty text → /scrape chip; override and success skip", () => {
  assert.equal(pageDeixis("can you see this tab? write the prompt"), true);
  assert.equal(pageDeixis("what is 2+2?"), false);
  assert.equal(allowsBlind("proceed without page text"), true);

  const empty = {
    ok: true,
    injectable: true,
    pageUrl: "https://chat.example.org/room",
    pageTitle: "AI CHATBOT",
    text: "",
    withTextRequested: true,
  };
  assert.equal(blindNeeded(empty, "can you see this tab? write the prompt"), true);
  assert.equal(blindNeeded(empty, "proceed without page text and write the prompt"), false);
  assert.equal(
    blindNeeded({ ...empty, text: "full body here" }, "can you see this tab?"),
    false
  );
  assert.equal(blindNeeded(empty, "write a haiku about rain"), false);

  const chips = blindChips(empty);
  assert.deepEqual(chips.map((c) => c.fill), ["/scrape"]);
});

test("multi-tab ledger: mixed ok/empty/not_injectable + fair-share omit", () => {
  const mixed = packMulti(
    [
      {
        title: "A",
        url: "https://a.example/",
        active: true,
        injectable: true,
        one: { text: "alpha body ".repeat(200) },
      },
      {
        title: "B",
        url: "https://b.example/",
        injectable: true,
        one: { text: "" },
      },
      {
        title: "C",
        url: "chrome://settings",
        injectable: false,
      },
    ],
    { withText: true, focusMode: "all", budget: 24000 }
  );
  assert.equal(mixed.bodiesOk, 1);
  assert.match(mixed.coverageLedger, /\[ok\] A/);
  assert.match(mixed.coverageLedger, /\[empty\] B/);
  assert.match(mixed.coverageLedger, /\[not_injectable\] C/);
  assert.match(mixed.text, /alpha body/);
  assert.match(mixed.text, /### B\n\(no page text\)/);

  const allEmpty = packMulti(
    [
      { title: "X", url: "https://x.example/", injectable: true, one: { text: "" } },
      { title: "Y", url: "https://y.example/", injectable: true, one: { text: "", reason: "text_failed" } },
    ],
    { withText: true, focusMode: "all" }
  );
  assert.equal(allEmpty.bodiesOk, 0);
  assert.match(allEmpty.coverageLedger, /\[empty\] X/);
  assert.match(allEmpty.coverageLedger, /\[error:text_failed\] Y/);

  assert.equal(
    blindNeeded(
      {
        ok: true,
        withTextRequested: true,
        focusMode: "all",
        bodiesOk: 0,
        text: allEmpty.text,
      },
      "compare these pages"
    ),
    true
  );
  assert.equal(
    blindNeeded(
      {
        ok: true,
        withTextRequested: true,
        focusMode: "all",
        bodiesOk: 2,
        text: "### A\nhi",
      },
      "compare these pages"
    ),
    false
  );
  assert.equal(
    blindNeeded(
      {
        ok: true,
        withTextRequested: true,
        focusMode: "all",
        bodiesOk: 0,
        text: allEmpty.text,
      },
      "proceed without page text"
    ),
    false
  );
});

test("captureTabsByIds keeps ledger + bodies for selected set", async () => {
  const prev = global.chrome;
  const tabs = {
    10: { id: 10, url: "https://a.example/", title: "A" },
    11: { id: 11, url: "https://b.example/", title: "B" },
  };
  global.chrome = {
    tabs: {
      get: async (id) => tabs[id],
    },
    scripting: {
      executeScript: async (opts) => {
        if (opts.files) return [];
        const id = opts.target.tabId;
        return [
          {
            result: {
              text: id === 10 ? "body-a" : "body-b",
              pageUrl: tabs[id].url,
              pageTitle: tabs[id].title,
            },
          },
        ];
      },
    },
  };
  try {
    const ctx = await global.pcHubCaptureTabsByIds([10, 11], { withText: true });
    assert.equal(ctx.focusMode, "tabs");
    assert.equal(ctx.bodiesOk, 2);
    assert.match(ctx.coverageLedger, /\[ok\] A/);
    assert.match(ctx.coverageLedger, /\[ok\] B/);
    assert.match(ctx.text, /body-a/);
    assert.match(ctx.text, /body-b/);
  } finally {
    if (prev === undefined) delete global.chrome;
    else global.chrome = prev;
  }
});
