// Shared page-media scanner (extension/media-scan-lib.js): pure helpers run in plain node; the
// DOM scan needs jsdom (PC_HUB_JSDOM_DIR=<dir with node_modules/jsdom>) and skips without it.
const test = require("node:test");
const assert = require("node:assert/strict");
const { loadJsdom } = require("./helpers/hub-harness.js");

require("../extension/media-scan-lib.js");
const S = globalThis.pcHubMediaScan;

test("srcset: picks the widest w-descriptor, then the highest x-density", () => {
  assert.equal(S.bestUrlFromSrcset("a.jpg 320w, b.jpg 1280w, c.jpg 640w"), "b.jpg");
  assert.equal(S.bestUrlFromSrcset("a.jpg 1x,b.jpg 2x"), "b.jpg");
  assert.equal(S.bestUrlFromSrcset("only.jpg"), "only.jpg");
  assert.equal(S.bestUrlFromSrcset(""), "");
});

test("candidates: full-size beats thumb, and /thumbs/ is upgraded to /images/", () => {
  const base = "https://ex.com/g/";
  assert.equal(S.bestUrlFromCandidates(["/thumb_small.jpg", "/photos/full/1.jpg"], base), "https://ex.com/photos/full/1.jpg");
  assert.equal(S.bestUrlFromCandidates(["https://ex.com/thumbs/1.jpg"], base), "https://ex.com/images/1.jpg");
  assert.equal(S.upgradePixelWidthThumb("https://ex.com/a/pic_300px.jpg?x=1"), "https://ex.com/a/pic.jpg?x=1");
  assert.equal(S.heuristicUpgrade("https://ex.com/a.jpg?w=300&q=80"), "https://ex.com/a.jpg?q=80");
});

test("video scoring: manifest > 1080p > 480p > preview > blob", () => {
  const order = ["https://v/master.m3u8", "https://v/clip_1080.mp4", "https://v/clip_480p.mp4", "https://v/preview.mp4", "blob:https://v/x"];
  const sorted = order.slice().sort((a, b) => S.scoreVideoUrl(b) - S.scoreVideoUrl(a));
  assert.deepEqual(sorted, order);
});

test("direct-image and html-page guards", () => {
  assert.ok(S.isLikelyDirectImageUrl("https://f.com/attachments/cat-jpg.12345/"));
  assert.ok(!S.isLikelyDirectImageUrl("https://f.com/post/12"));
  assert.ok(S.isLikelyHtmlPageUrl("https://x.com/videos/abc"));
  assert.ok(!S.isLikelyHtmlPageUrl("https://x.com/videos/abc.mp4"));
});

test("URL rules apply only on the matching host; suggestions spot thumb patterns", () => {
  const rules = [{ domain: "ex.com", mode: "regex", replaceFrom: "_\\d+px(\\.jpg)$", replaceTo: "$1" }];
  assert.equal(S.applyUrlRules("https://cdn.ex.com/a_300px.jpg", rules, "www.ex.com"), "https://cdn.ex.com/a.jpg");
  assert.equal(S.applyUrlRules("https://cdn.ex.com/a_300px.jpg", rules, "other.org"), "https://cdn.ex.com/a_300px.jpg");
  const labels = S.suggestUrlRules(["https://e/a_300px.jpg", "https://e/thumbs/b.jpg"]).map((s) => s.label);
  assert.equal(labels.length, 2);
});

test("detail page HTML: og:video wins, then og:image, relative URLs resolved", () => {
  const page = "https://ex.com/post/1";
  assert.deepEqual(S.parseDetailPageMedia('<meta property="og:video:url" content="https://cdn/v.mp4"><meta property="og:image" content="https://cdn/i.jpg">', page), { url: "https://cdn/v.mp4", type: "video" });
  assert.deepEqual(S.parseDetailPageMedia('<meta content="/full/i.jpg" property="og:image">', page), { url: "https://ex.com/full/i.jpg", type: "image" });
  assert.deepEqual(S.parseDetailPageMedia('<img class="main-photo" src="//cdn/big.png">', page), { url: "https://cdn/big.png", type: "image" });
  assert.equal(S.parseDetailPageMedia("<p>nothing</p>", page), null);
});

test("mergeFrameScans dedupes by src across frames, top frame first", () => {
  const m = S.mergeFrameScans([
    { pageUrl: "https://top/", pageTitle: "Top", items: [{ src: "a" }, { src: "b" }], suggestions: [{ replaceFrom: "x" }] },
    null,
    { pageUrl: "https://frame/", items: [{ src: "b" }, { src: "c" }], suggestions: [{ replaceFrom: "x" }] },
  ]);
  assert.equal(m.pageUrl, "https://top/");
  assert.deepEqual(m.items.map((i) => i.src), ["a", "b", "c"]);
  assert.equal(m.suggestions.length, 1);
});

test("dedupeKey collapses http/www/tracking; keeps size params; itemCategory maps types", () => {
  assert.equal(
    S.dedupeKey("http://www.ex.com/a.jpg?utm_source=x&w=300"),
    S.dedupeKey("https://ex.com/a.jpg?w=300"),
  );
  assert.notEqual(S.dedupeKey("https://ex.com/a.jpg?w=300"), S.dedupeKey("https://ex.com/a.jpg?w=600"));
  assert.equal(
    S.mergeFrameScans([
      { items: [{ src: "https://ex.com/a.jpg?utm_campaign=1" }, { src: "http://www.ex.com/a.jpg" }] },
    ]).items.length,
    1,
  );
  assert.equal(S.itemCategory({ type: "image", src: "https://x/a.png" }), "image");
  assert.equal(S.itemCategory({ type: "video", src: "https://x/a.mp4" }), "video");
  assert.equal(S.itemCategory({ type: "article", src: "https://x/post/1" }), "article");
  assert.equal(S.itemCategory({ type: "page", src: "https://x/story" }), "article");
  assert.equal(S.itemCategory({ type: "widget", src: "blob:https://x/1" }), "other");
});

const JSDOM = loadJsdom();
test("scanDocument: lazy, srcset, picture, shadow DOM, video, meta, JSON-LD, links, detail pages", { skip: JSDOM ? false : "jsdom not installed" }, () => {
  const html = `<!doctype html><html><head>
    <title>T</title>
    <meta property="og:image" content="/og.jpg">
    <script type="application/ld+json">{"@graph":[{"@type":"VideoObject","contentUrl":"https://cdn.ex.com/ld.mp4"}]}</script>
  </head><body>
    <img data-src="/lazy/full.jpg" src="/spacer.gif">
    <img srcset="/s/a-320.jpg 320w, /s/a-1600.jpg 1600w">
    <picture><source srcset="/p/big.webp 2x"><img src="/p/small.jpg"></picture>
    <a href="/post/42"><img src="/thumbs/42.jpg"></a>
    <div id="host"></div>
    <video poster="/poster.jpg"><source src="/v/clip_480p.mp4"><source src="/v/clip_1080.mp4"></video>
    <a href="/files/raw.png">raw</a>
    <a href="/files/movie.webm">movie</a>
  </body></html>`;
  const dom = new JSDOM(html, { url: "https://ex.com/gallery" });
  const host = dom.window.document.getElementById("host").attachShadow({ mode: "open" });
  host.innerHTML = '<img src="/shadow/in-shadow.jpg">';
  const r = S.scanDocument(dom.window.document, { canvas: false, background: false });
  const srcs = r.items.map((i) => i.src);
  for (const want of [
    "https://ex.com/lazy/full.jpg",
    "https://ex.com/s/a-1600.jpg",
    "https://ex.com/p/big.webp",
    "https://ex.com/images/42.jpg",
    "https://ex.com/shadow/in-shadow.jpg",
    "https://ex.com/v/clip_1080.mp4",
    "https://ex.com/og.jpg",
    "https://cdn.ex.com/ld.mp4",
    "https://ex.com/files/raw.png",
    "https://ex.com/files/movie.webm",
  ]) {
    assert.ok(srcs.includes(want), "missing " + want + " in " + JSON.stringify(srcs));
  }
  assert.ok(!srcs.includes("https://ex.com/v/clip_480p.mp4"), "lower-quality source must lose to 1080");
  const thumb = r.items.find((i) => i.src === "https://ex.com/images/42.jpg");
  assert.equal(thumb.detailPageUrl, "https://ex.com/post/42");
  assert.equal(thumb.fallbackSrc, "https://ex.com/thumbs/42.jpg", "guessed full-size URL keeps the real thumb as fallback");
  assert.equal(r.items.find((i) => i.src === "https://ex.com/s/a-1600.jpg").fallbackSrc, undefined, "declared srcset URL needs no fallback");
  const vid = r.items.find((i) => i.src === "https://ex.com/v/clip_1080.mp4");
  assert.equal(vid.type, "video");
  assert.equal(vid.posterUrl, "https://ex.com/poster.jpg");
  assert.ok(r.suggestions.some((s) => /thumbs/.test(s.label)));
});
