// Pure unit tests for vincent-search.js (no jsdom / Vault).
"use strict";

const path = require("path");
const assert = require("assert");

const modPath = path.join(__dirname, "..", "extension", "vincent-search.js");

function load() {
  const g = globalThis;
  delete g.pcHubParseSearchSlash;
  delete g.pcHubSearchIntent;
  delete g.pcHubVincentSearch;
  delete g.pcHubVincentSearchStatus;
  delete g.pcHubShouldOfferSearchDeepen;
  delete g.pcHubBuildSearchOffer;
  delete require.cache[require.resolve(modPath)];
  require(modPath);
  return {
    parse: g.pcHubParseSearchSlash,
    intent: g.pcHubSearchIntent,
    shouldOffer: g.pcHubShouldOfferSearchDeepen,
    buildOffer: g.pcHubBuildSearchOffer,
    runSearch: g.pcHubVincentSearch,
  };
}

async function main() {
  const { parse, intent, shouldOffer, buildOffer, runSearch } = load();

  assert.strictEqual(parse("/search foo bar").query, "foo bar");
  assert.strictEqual(parse("/SEARCH  x").query, "x");
  assert.strictEqual(parse("/search").query, "");
  assert.strictEqual(parse("/scrape"), null);
  assert.strictEqual(intent("/search hi"), "run");
  assert.strictEqual(intent("search the web for cats"), "chat");

  assert.strictEqual(shouldOffer({ ok: true, offerSearchDeepen: true, fromSearch: false }), true);
  assert.strictEqual(shouldOffer({ ok: true, offerSearchDeepen: true, fromSearch: true }), false);
  assert.strictEqual(shouldOffer({ ok: false, offerSearchDeepen: true }), false);
  assert.strictEqual(shouldOffer({ ok: true, offerSearchDeepen: false }), false);
  assert.strictEqual(shouldOffer({ ok: true }), false);

  const withPx = buildOffer("powercore vault", {
    firecrawl_configured: true,
    perplexity_configured: true,
    perplexity_model: "sonar",
  });
  assert.strictEqual(withPx.query, "powercore vault");
  assert.strictEqual(withPx.firecrawl.enabled, true);
  assert.strictEqual(withPx.perplexity.enabled, true);
  assert.match(withPx.firecrawl.label, /Firecrawl/i);
  assert.match(withPx.perplexity.label, /Perplexity/i);

  const noPx = buildOffer("q", {
    firecrawl_configured: false,
    perplexity_configured: false,
    perplexity_hint: "Save a Perplexity API key in Vault first",
  });
  assert.strictEqual(noPx.firecrawl.enabled, false);
  assert.strictEqual(noPx.perplexity.enabled, false);
  assert.match(noPx.perplexity.tip, /Vault/i);

  // Default Ask path must not call search — only runSearch invokes Vault.
  let searchPosts = 0;
  globalThis.pcHubVaultFetch = async (path, opts) => {
    if (String(path).includes("/search") && opts && opts.method === "POST") {
      searchPosts += 1;
      return {
        ok: true,
        async json() {
          return { ok: true, markdown: "hits", provider: opts.body && JSON.parse(opts.body).provider };
        },
      };
    }
    return { ok: true, async json() { return {}; } };
  };
  assert.strictEqual(searchPosts, 0);
  assert.strictEqual(shouldOffer({ ok: true, offerSearchDeepen: true }), true);
  assert.strictEqual(searchPosts, 0, "building/offering chips must not hit search HTTP");

  const body = await runSearch("hello", 8, "firecrawl");
  assert.strictEqual(searchPosts, 1);
  assert.ok(body && body.markdown === "hits");

  console.log("vincent-search.test.js: ok");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
