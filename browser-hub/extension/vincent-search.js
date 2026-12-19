// Vincent web search: /search <query> → Vault POST /v1/vincent/search
// Firecrawl when FIRECRAWL_API_KEY is in Vault; Perplexity when PERPLEXITY_API_KEY is.
// Post-completion chips can pass provider=firecrawl|perplexity (never auto on first Ask).

(function (global) {
  const SEARCH_SLASH = /^\/search(?:\s+([\s\S]*))?$/i;

  function parseSearchSlash(text) {
    const m = SEARCH_SLASH.exec(String(text || "").trim());
    if (!m) return null;
    return { command: "search", query: (m[1] || "").trim() };
  }

  function searchIntent(text) {
    if (parseSearchSlash(text)) return "run";
    return "chat";
  }

  async function vaultJson(path, opts, timeoutMs) {
    if (typeof global.pcHubVaultFetch !== "function") {
      throw new Error("Vault bridge missing.");
    }
    const res = await global.pcHubVaultFetch(path, opts || {}, timeoutMs);
    let body = {};
    try {
      body = await res.json();
    } catch (_) {
      body = {};
    }
    return { res, body, ok: !!(res && res.ok), status: res ? res.status : 0 };
  }

  /** Pure: whether finishAskTurn should attach deepen chips (LLM path only). */
  function shouldOfferSearchDeepen(flags) {
    const f = flags || {};
    if (!f.ok) return false;
    if (f.fromSearch) return false;
    if (f.offerSearchDeepen === false) return false;
    return !!f.offerSearchDeepen;
  }

  /**
   * Pure: build chip payload from Vault search-status.
   * Each chip is enabled only when its key is in Vault.
   */
  function buildSearchOffer(query, status) {
    const q = String(query || "").trim().slice(0, 500);
    const st = status && typeof status === "object" ? status : {};
    const pxOk = !!st.perplexity_configured;
    return {
      query: q,
      firecrawl: {
        id: "firecrawl",
        label: "Use Firecrawl search?",
        enabled: !!st.firecrawl_configured,
        tip: st.firecrawl_configured
          ? "Live hits via Vault Firecrawl"
          : "Add FIRECRAWL_API_KEY in Vault → Secrets",
      },
      perplexity: {
        id: "perplexity",
        label: "Use Perplexity?",
        enabled: pxOk,
        tip: pxOk
          ? `Perplexity ${st.perplexity_model || "sonar"} via Vault`
          : st.perplexity_hint || "Save a Perplexity API key in Vault first",
      },
    };
  }

  async function fetchSearchStatus() {
    const { ok, body, status } = await vaultJson("/v1/vincent/search-status", { method: "GET" }, 15000);
    if (!ok) {
      throw new Error((body && body.error) || `HTTP ${status}` || "search_status_failed");
    }
    return body || {};
  }

  async function runSearch(query, limit, provider) {
    const q = String(query || "").trim();
    if (!q) {
      return {
        ok: false,
        error: "empty_query",
        markdown: "Usage: `/search <query>` — e.g. `/search powercore vault rotator`",
        hits: [],
      };
    }
    const prov = String(provider || "auto").trim().toLowerCase() || "auto";
    const { ok, body, status } = await vaultJson(
      "/v1/vincent/search",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: q, limit: limit || 8, provider: prov }),
      },
      45000
    );
    if (!ok && !(body && body.markdown)) {
      const detail = (body && body.detail) || body || {};
      throw new Error(
        (detail && detail.error) || (body && body.error) || `HTTP ${status}` || "search_failed"
      );
    }
    return body;
  }

  global.pcHubParseSearchSlash = parseSearchSlash;
  global.pcHubSearchIntent = searchIntent;
  global.pcHubVincentSearch = runSearch;
  global.pcHubVincentSearchStatus = fetchSearchStatus;
  global.pcHubShouldOfferSearchDeepen = shouldOfferSearchDeepen;
  global.pcHubBuildSearchOffer = buildSearchOffer;
})(typeof window !== "undefined" ? window : globalThis);
