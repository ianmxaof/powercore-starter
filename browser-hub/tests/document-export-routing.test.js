// Document-export auto-sorter helpers (extension/download-routing.js).
const test = require("node:test");
const assert = require("node:assert/strict");

require("../extension/download-routing.js");

const {
  pcHubDomainFolderKey,
  pcHubChatExportDomainKey,
  pcHubExportTitleStem,
  pcHubDocumentExportPath,
  pcHubSanitizeFolder,
  pcHubExportLeaf,
  pcHubExportNumericId,
  pcHubExportTimestamp,
} = globalThis;

test("domain key: github hosts collapse to github", () => {
  assert.equal(pcHubDomainFolderKey("https://github.com/org/repo"), "github");
  assert.equal(pcHubDomainFolderKey("https://www.github.com/x"), "github");
  assert.equal(pcHubDomainFolderKey("https://gist.github.com/u/1"), "github");
  assert.equal(pcHubDomainFolderKey("github.com"), "github");
});

test("domain key: distinct registrable labels differ", () => {
  assert.equal(pcHubDomainFolderKey("https://gitlab.com/a/b"), "gitlab");
  assert.notEqual(
    pcHubDomainFolderKey("https://github.com/a"),
    pcHubDomainFolderKey("https://gitlab.com/a")
  );
});

test("same domain key reused across exports (idempotent folder segment)", () => {
  const a = pcHubDocumentExportPath({
    baseFolder: "PowerCore Hub",
    title: "Pipeline Fit Scan — apifreaks-dashboard",
    domainKey: pcHubDomainFolderKey("https://github.com/apifreaks/dashboard"),
  });
  const b = pcHubDocumentExportPath({
    baseFolder: "PowerCore Hub",
    title: "Pipeline Fit Scan — yogsec-hacking-tools",
    domainKey: pcHubDomainFolderKey("https://www.github.com/yogsec/tools"),
  });
  assert.match(a, /^PowerCore Hub\/github\//);
  assert.match(b, /^PowerCore Hub\/github\//);
  assert.equal(a.split("/")[1], b.split("/")[1]);
});

test("chat domain: explicit pageUrl wins; else first message URL; else vincent-chats", () => {
  assert.equal(
    pcHubChatExportDomainKey({ pageUrl: "https://docs.gitlab.com/ee/" }),
    "gitlab"
  );
  assert.equal(
    pcHubChatExportDomainKey({
      messages: [{ role: "user", content: "see https://github.com/x/y please" }],
    }),
    "github"
  );
  assert.equal(pcHubChatExportDomainKey({ messages: [{ role: "user", content: "no links" }] }), "vincent-chats");
});

test("title stem Pattern A and Pattern B", () => {
  const a = pcHubExportTitleStem("Pipeline Fit Scan — apifreaks-dashboard");
  assert.match(a, /Pipeline Fit Scan/);
  assert.match(a, /apifreaks-dashboard/);
  assert.ok(!a.includes("\u2014"));
  // Windows forbids `?` in filenames — stem keeps the sentence, drops the mark.
  const b = pcHubExportTitleStem("Can one of our skills use this tool?");
  assert.equal(b, "Can one of our skills use this tool");
  assert.ok(!/^[0-9a-f-]{32,}$/i.test(b));
});

test("document path is Downloads-relative (no absolute / drive / ..)", () => {
  const p = pcHubDocumentExportPath({
    baseFolder: "C:/Users/me/Documents",
    title: "Hello",
    domainKey: "github",
  });
  assert.ok(!p.includes(".."));
  assert.ok(!/^[a-zA-Z]:/.test(p));
  assert.ok(!p.startsWith("/"));
  // Sanitize turns drive-like input into safe segments under relative tree.
  assert.equal(pcHubSanitizeFolder("C:/Users/me"), "C_/Users/me");
  assert.match(p, /github\/Hello__0_\d{8}-\d{4}\.md$/);
});

test("sortByDomain false keeps dated media-style path", () => {
  const p = pcHubDocumentExportPath({
    baseFolder: "PowerCore Hub",
    title: "Hello World",
    sortByDomain: false,
    date: new Date("2026-11-08T12:00:00Z"),
  });
  assert.match(p, /^PowerCore Hub\/2026-11-08\/Hello World__0_20261108-1200\.md$/);
});

test("markdown data URL is not a blob UUID scheme", () => {
  const url = globalThis.pcHubMarkdownDataUrl("# Pipeline Fit Scan — x\n");
  assert.match(url, /^data:text\/markdown;charset=utf-8,/);
  assert.ok(!url.startsWith("blob:"));
  assert.ok(decodeURIComponent(url.split(",")[1]).includes("Pipeline Fit Scan"));
});

test("uuid stems are rejected as export leaf names", () => {
  assert.equal(globalThis.pcHubLooksLikeUuidStem("a904b5e9-d4d9-4d7e-b5e7-b9e786d885d7.md"), true);
  assert.equal(globalThis.pcHubLooksLikeUuidStem("c334-43b6-80ad-5fc03e11bb19"), true);
  assert.equal(globalThis.pcHubLooksLikeUuidStem("Pipeline Fit Scan — apifreaks-dashboard"), false);
});

const CHAT_ID = "a904b5e9-d4d9-4d7e-b5e7-b9e786d885d7";
const UUID_ONLY = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(\.md)?$/i;

test("numeric id: first 8 hex of chat id as decimal; non-hex hashed; none -> 0", () => {
  assert.equal(pcHubExportNumericId(CHAT_ID), String(parseInt("a904b5e9", 16)));
  assert.equal(pcHubExportNumericId(CHAT_ID), "2835658217");
  assert.match(pcHubExportNumericId("chat-xyz"), /^\d+$/);
  assert.equal(pcHubExportNumericId("chat-xyz"), pcHubExportNumericId("chat-xyz"));
  assert.equal(pcHubExportNumericId(""), "0");
  assert.equal(pcHubExportNumericId(null), "0");
});

test("timestamp: updatedAt UTC YYYYMMDD-HHMM; falls back to export time", () => {
  assert.equal(pcHubExportTimestamp("2026-11-08T09:05:59Z"), "20261108-0905");
  assert.equal(pcHubExportTimestamp("2026-11-08T23:59:00-05:00"), "20261109-0459");
  assert.equal(pcHubExportTimestamp(Date.UTC(2026, 0, 2, 3, 4)), "20260102-0304");
  assert.equal(pcHubExportTimestamp("", new Date(Date.UTC(2026, 5, 7, 8, 9))), "20260607-0809");
  assert.equal(pcHubExportTimestamp("garbage", new Date(Date.UTC(2026, 5, 7, 8, 9))), "20260607-0809");
});

test("Pattern A rail title -> {title}__{id}_{ts}.md, never download.md / UUID-only", () => {
  const title = "Pipeline Fit Scan — apifreaks-dashboard";
  const leaf = pcHubExportLeaf({
    titles: [title],
    chatId: CHAT_ID,
    updatedAt: "2026-11-08T14:30:00Z",
  });
  assert.equal(leaf, "Pipeline Fit Scan - apifreaks-dashboard__2835658217_20261108-1430.md");
  assert.ok(leaf.includes("Pipeline Fit Scan"));
  assert.match(leaf, /__\d+_\d{8}-\d{4}\.md$/);
  assert.notEqual(leaf, "download.md");
  assert.ok(!UUID_ONLY.test(leaf));
});

test("Pattern B sentence title keeps text (illegal chars sanitized only)", () => {
  const leaf = pcHubExportLeaf({
    titles: ["Can one of our skills use this tool?"],
    chatId: CHAT_ID,
    updatedAt: "2026-11-08T14:30:00Z",
  });
  assert.equal(leaf, "Can one of our skills use this tool__2835658217_20261108-1430.md");
});

test("UUID / download / empty title sources skip to next source, then chat", () => {
  const now = new Date(Date.UTC(2026, 10, 8, 1, 2));
  const next = pcHubExportLeaf({
    titles: ["", CHAT_ID + ".md", "download", "Real Title"],
    chatId: CHAT_ID,
    now,
  });
  assert.equal(next, "Real Title__2835658217_20261108-0102.md");
  for (const titles of [[], [""], [CHAT_ID], ["download"], ["New chat"], [null, undefined]]) {
    const leaf = pcHubExportLeaf({ titles, chatId: CHAT_ID, now });
    assert.equal(leaf, "chat__2835658217_20261108-0102.md");
    assert.notEqual(leaf, "download.md");
  }
  assert.equal(pcHubExportLeaf({ now }), "chat__0_20261108-0102.md");
});

test("document path leaf equals builder output under {base}/{domain}/", () => {
  const chat = {
    id: CHAT_ID,
    updatedAt: "2026-11-08T14:30:00Z",
    messages: [{ role: "user", content: "look at https://github.com/apifreaks/dashboard" }],
  };
  const leaf = pcHubExportLeaf({
    titles: ["Pipeline Fit Scan — apifreaks-dashboard"],
    chatId: CHAT_ID,
    chat,
  });
  const routed = pcHubDocumentExportPath({ baseFolder: "PowerCore Hub", leaf, chat });
  assert.equal(routed, `PowerCore Hub/github/${leaf}`);
  // Same via title path (no explicit leaf): leaf still carries id + timestamp.
  const viaTitle = pcHubDocumentExportPath({
    baseFolder: "PowerCore Hub",
    title: "Pipeline Fit Scan — apifreaks-dashboard",
    chat,
  });
  assert.equal(viaTitle, routed);
  assert.ok(!routed.endsWith("/download.md"));
});
