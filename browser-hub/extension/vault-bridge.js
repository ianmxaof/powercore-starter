// PowerCore Vault bridge (dual-origin vaultFetch). Hub's host_permissions (http://*/*, https://*/*)
// already cover 127.0.0.1:18792/localhost:18792.
// Calls carry the pairing token Vault issues on "Connect to Vault" (see pcHubVaultPairStart).

const PC_HUB_VAULT_BASES = ["http://127.0.0.1:18792", "http://localhost:18792"];
const PC_HUB_VAULT_TIMEOUT_MS = 2500;
// LLM completions are slow; the short health/providers timeout must not abort Ask.
const PC_HUB_QUICKASK_TIMEOUT_MS = 120000;
try {
  globalThis.PC_HUB_QUICKASK_TIMEOUT_MS = PC_HUB_QUICKASK_TIMEOUT_MS;
} catch (_) {
  /* non-window context */
}

async function pcHubFetchWithTimeout(url, options, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => {
    try {
      controller.abort(new Error(`Vault request timed out after ${Math.round(timeoutMs / 1000)}s`));
    } catch (_) {
      controller.abort();
    }
  }, timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } catch (e) {
    // Chrome often surfaces AbortError as "signal is aborted without reason"
    const name = e && e.name;
    const msg = (e && e.message) || "";
    if (name === "AbortError" || /aborted/i.test(msg)) {
      const reason =
        (controller.signal && controller.signal.reason && controller.signal.reason.message) ||
        (typeof controller.signal.reason === "string" ? controller.signal.reason : "") ||
        `Vault request timed out after ${Math.round(timeoutMs / 1000)}s`;
      throw new Error(reason);
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

// Pairing: Vault asks the user to Allow this browser once, then hands back a token that every
// call carries in X-PowerCore-Pair. Stored in chrome.storage.local so the service worker and the
// Hub page share it; the onChanged listener keeps each context's cached copy current.
const PC_HUB_PAIR_KEY = "pcHubVaultPair";
const PC_HUB_PAIR_HEADER = "X-PowerCore-Pair";
const PC_HUB_PAIR_POLL_MS = 1500;
const PC_HUB_PAIR_MAX_MS = 300000;
let pcHubPairToken = null;
let pcHubPairLoaded = false;

function pcHubPairStorage() {
  try {
    return typeof chrome !== "undefined" && chrome.storage && chrome.storage.local ? chrome.storage.local : null;
  } catch (_) {
    return null;
  }
}

try {
  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.onChanged) {
    chrome.storage.onChanged.addListener((changes, area) => {
      if (area === "local" && changes[PC_HUB_PAIR_KEY]) {
        const v = changes[PC_HUB_PAIR_KEY].newValue;
        pcHubPairToken = typeof v === "string" && v ? v : null;
        pcHubPairLoaded = true;
      }
    });
  }
} catch (_) {
  /* no storage events in this context: the token is re-read on first use */
}

function pcHubPairTokenGet() {
  if (pcHubPairLoaded) return Promise.resolve(pcHubPairToken);
  const store = pcHubPairStorage();
  if (!store) return Promise.resolve(null);
  return new Promise((resolve) => {
    try {
      store.get(PC_HUB_PAIR_KEY, (r) => {
        const v = r && r[PC_HUB_PAIR_KEY];
        pcHubPairToken = typeof v === "string" && v ? v : null;
        pcHubPairLoaded = true;
        resolve(pcHubPairToken);
      });
    } catch (_) {
      resolve(null);
    }
  });
}

function pcHubPairTokenSet(token) {
  pcHubPairToken = token || null;
  pcHubPairLoaded = true;
  const store = pcHubPairStorage();
  if (!store) return Promise.resolve(false);
  return new Promise((resolve) => {
    try {
      if (token) store.set({ [PC_HUB_PAIR_KEY]: token }, () => resolve(true));
      else store.remove(PC_HUB_PAIR_KEY, () => resolve(true));
    } catch (_) {
      resolve(false);
    }
  });
}

async function pcHubWithPair(options) {
  const token = await pcHubPairTokenGet();
  if (!token) return options || {};
  const opts = { ...(options || {}) };
  opts.headers = { ...(opts.headers || {}), [PC_HUB_PAIR_HEADER]: token };
  return opts;
}

// Tries 127.0.0.1 then localhost, each capped at timeoutMs so a
// filtered/firewalled port can't hang the Vault status strip indefinitely.
// Returns the Response on the first origin that responds at all (even a 4xx/
// 5xx counts as "responded" — only a network failure/timeout moves on to the
// next base). Throws only if every base fails.
async function pcHubVaultFetch(path, options, timeoutMs) {
  const budget = typeof timeoutMs === "number" ? timeoutMs : PC_HUB_VAULT_TIMEOUT_MS;
  const sent = await pcHubWithPair(options);
  let lastErr = null;
  for (const base of PC_HUB_VAULT_BASES) {
    try {
      return await pcHubFetchWithTimeout(base + path, sent, budget);
    } catch (e) {
      lastErr = e;
    }
  }
  throw lastErr || new Error("Vault service unreachable");
}

/** Has Vault approved this browser? (A stored token; Vault may still have revoked it.) */
async function pcHubVaultIsPaired() {
  return !!(await pcHubPairTokenGet());
}

/**
 * Ask Vault to pair. ``onCode(code)`` shows the 6-digit code the user should see in Vault's
 * "Connect Browser Hub?" prompt. Resolves {ok:true} once allowed, else {ok:false, reason}.
 * ``wait`` is injectable for tests.
 */
async function pcHubVaultPairStart(onCode, wait) {
  const sleep = wait || ((ms) => new Promise((r) => setTimeout(r, ms)));
  let req;
  try {
    const res = await pcHubVaultFetch("/v1/bridge/pair/request", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client: "Browser Hub" }),
    });
    if (res.status === 404) return { ok: false, reason: "old_vault" };
    if (!res.ok) return { ok: false, reason: "refused" };
    req = await res.json();
  } catch (_) {
    return { ok: false, reason: "offline" };
  }
  if (!req || !req.request_id) return { ok: false, reason: "refused" };
  if (typeof onCode === "function") onCode(String(req.code || ""));
  for (let waited = 0; waited < PC_HUB_PAIR_MAX_MS; waited += PC_HUB_PAIR_POLL_MS) {
    await sleep(PC_HUB_PAIR_POLL_MS);
    let st;
    try {
      const res = await pcHubVaultFetch("/v1/bridge/pair/status/" + encodeURIComponent(req.request_id), {});
      st = await res.json();
    } catch (_) {
      continue; // a blip while the user is reading the prompt: keep waiting
    }
    if (st && st.state === "approved" && st.token) {
      await pcHubPairTokenSet(st.token);
      return { ok: true };
    }
    if (st && (st.state === "denied" || st.state === "expired")) return { ok: false, reason: st.state };
  }
  return { ok: false, reason: "expired" };
}

async function pcHubVaultHealth() {
  try {
    const res = await pcHubVaultFetch("/health", {});
    if (!res.ok) return { online: false };
    const data = await res.json();
    return { online: data && data.status === "ok" };
  } catch (_) {
    return { online: false };
  }
}

/** Ownership list only (which add-ons this Vault has). */
async function pcHubVaultEntitlements() {
  try {
    const res = await pcHubVaultFetch("/v1/entitlements", {});
    if (!res.ok) return { ok: false, owned: [] };
    const data = await res.json();
    return { ok: true, owned: Array.isArray(data.owned) ? data.owned : [] };
  } catch (_) {
    return { ok: false, owned: [] };
  }
}

// Returns { ok: true, providers, note } | { ok: false, reason: "offline" | "not_found" | "error" }
async function pcHubQuickAskProviders() {
  try {
    const res = await pcHubVaultFetch("/v1/quickask/providers", {});
    if (res.status === 404) return { ok: false, reason: "not_found" };
    if (!res.ok) return { ok: false, reason: "error" };
    const data = await res.json();
    return { ok: true, providers: data.providers || [], note: data.note || "" };
  } catch (_) {
    return { ok: false, reason: "offline" };
  }
}

async function pcHubQuickAskAsk(messages, provider, modelId) {
  try {
    const res = await pcHubVaultFetch(
      "/v1/quickask/ask",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages, provider, model_id: modelId || null }),
      },
      PC_HUB_QUICKASK_TIMEOUT_MS
    );
    const data = await res.json().catch(() => ({}));
    // ...data spread FIRST, ok:false LAST — a non-2xx response body that
    // happened to carry ok:true (shouldn't happen, but don't trust it) must
    // not override the fact that the HTTP status itself says it failed.
    if (!res.ok) return { ...data, ok: false, error: data.error || `HTTP ${res.status}` };
    return data;
  } catch (e) {
    return { ok: false, error: (e && e.message) || "request failed" };
  }
}

/** Rotator Auto ask (content-risk + failover). 402 when Rotator SKU locked. */
async function pcHubRotatorAsk(messages, routeOverride) {
  try {
    const res = await pcHubVaultFetch(
      "/v1/rotator/ask",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          messages,
          route_override: routeOverride || { route_mode: "auto" },
        }),
      },
      PC_HUB_QUICKASK_TIMEOUT_MS
    );
    const data = await res.json().catch(() => ({}));
    if (res.status === 402) {
      return {
        ...data,
        ok: false,
        error: data.error || "rotator_locked",
        upsell: data.upsell || null,
      };
    }
    if (!res.ok) return { ...data, ok: false, error: data.error || `HTTP ${res.status}` };
    return data;
  } catch (e) {
    return { ok: false, error: (e && e.message) || "request failed" };
  }
}

/**
 * NDJSON stream from /v1/rotator/ask/stream.
 * opts.onDelta(textChunk) — raw model deltas (may include think tags).
 * Resolves with the terminal done/error object (same shape as non-stream ask + type).
 */
async function pcHubRotatorAskStream(messages, routeOverride, opts) {
  const onDelta = opts && typeof opts.onDelta === "function" ? opts.onDelta : null;
  try {
    const res = await pcHubVaultFetch(
      "/v1/rotator/ask/stream",
      {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/x-ndjson" },
        body: JSON.stringify({
          messages,
          route_override: routeOverride || { route_mode: "auto" },
        }),
      },
      PC_HUB_QUICKASK_TIMEOUT_MS
    );
    if (res.status === 402) {
      const data = await res.json().catch(() => ({}));
      return {
        ...data,
        ok: false,
        error: data.error || "rotator_locked",
        upsell: data.upsell || null,
      };
    }
    if (res.status === 404) {
      // Older Vault — caller should fall back to non-stream ask.
      return { ok: false, error: "stream_unavailable" };
    }
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      return { ...data, ok: false, error: data.error || `HTTP ${res.status}` };
    }
    if (!res.body || typeof res.body.getReader !== "function") {
      return { ok: false, error: "stream_unavailable" };
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buf = "";
    let terminal = null;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!line) continue;
        let ev;
        try {
          ev = JSON.parse(line);
        } catch (_) {
          continue;
        }
        if (ev && ev.type === "delta" && typeof ev.text === "string") {
          if (onDelta) onDelta(ev.text);
        } else if (ev && (ev.type === "done" || ev.type === "error")) {
          terminal = ev;
        }
      }
    }
    if (buf.trim()) {
      try {
        const ev = JSON.parse(buf.trim());
        if (ev && (ev.type === "done" || ev.type === "error")) terminal = ev;
        else if (ev && ev.type === "delta" && onDelta) onDelta(ev.text || "");
      } catch (_) {}
    }
    if (!terminal) return { ok: false, error: "stream_incomplete" };
    return terminal;
  } catch (e) {
    return { ok: false, error: (e && e.message) || "request failed" };
  }
}

// Only treat a first-party PowerCore URL as safe to render as a clickable
// link — the daemon is local and normally trusted, but a response field
// shouldn't be able to point an "Ask" error state at an arbitrary https host.
function pcHubIsTrustedUpsellUrl(url) {
  if (typeof url !== "string") return false;
  try {
    const u = new URL(url);
    return u.protocol === "https:" && (u.hostname === "powercore.app" || u.hostname.endsWith(".powercore.app"));
  } catch (_) {
    return false;
  }
}

// Free Vincent prefs (custom instructions, sticky provider) — ungated.
// Same on-disk store as Vault gear / Rotator prefs; do not invent a Hub-only file.
async function pcHubQuickAskPrefsGet() {
  try {
    const res = await pcHubVaultFetch("/v1/quickask/prefs", {});
    if (res.status === 404) {
      // Older Vault: fall back to gated Rotator prefs (may be null when locked).
      return pcHubRotatorPrefsGet();
    }
    if (!res.ok) return null;
    const data = await res.json();
    return (data && data.prefs) || null;
  } catch (_) {
    return null;
  }
}

async function pcHubQuickAskPrefsPut(patch) {
  try {
    const res = await pcHubVaultFetch("/v1/quickask/prefs", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    if (res.status === 404) {
      return pcHubRotatorPrefsPut(patch);
    }
    if (!res.ok) return null;
    const data = await res.json();
    return (data && data.prefs) || null;
  } catch (_) {
    return null;
  }
}

// Legacy Rotator-gated prefs (402 when locked). Prefer pcHubQuickAskPrefs*.
async function pcHubRotatorPrefsGet() {
  try {
    const res = await pcHubVaultFetch("/v1/rotator/prefs", {});
    if (!res.ok) return null;
    const data = await res.json();
    return (data && data.prefs) || null;
  } catch (_) {
    return null;
  }
}

// Pure helper: a stable, order-independent key for a provider list, so the
// caller can tell "same providers as before" from "the set actually
// changed" without caring about response ordering. Used to decide whether
// the Vincent composer needs rebuilding (losing the user's draft/selection/
// in-flight answer) or can be left alone on a routine re-check.
function pcHubProviderSetKey(providers) {
  return (providers || [])
    .map((p) => p.provider)
    .slice()
    .sort()
    .join("\n");
}

// Pure decision logic, factored out so it's unit-testable without a fetch
// stub: does the sticky provider/model from (possibly null) prefs
// match one of the providers Vincent Single actually has a key for? If
// not — no match, or no prefs at all — returns null and the
// caller falls back to that provider's own `default_model` instead.
function pcHubSeedProviderFromPrefs(providers, prefs) {
  // Auto route: Hub shows the Auto option (content-risk + failover via Rotator).
  if (prefs && prefs.route_mode === "auto") {
    return { auto: true, provider: "__auto__", modelId: null };
  }
  // Only trust fixed_provider/fixed_model_id when route_mode is actually
  // "fixed" — PrefsBody allows route_mode "auto" with stale fixed_* values
  // left over from a previous fixed session, which wouldn't reflect what
  // the user's shared sticky route currently resolves to.
  if (!prefs || prefs.route_mode !== "fixed" || !prefs.fixed_provider) return null;
  const match = (providers || []).find((p) => p.provider === prefs.fixed_provider);
  if (!match) return null;
  return { provider: match.provider, modelId: prefs.fixed_model_id || match.default_model || null };
}

/** Prefs patch when the Vincent route dropdown changes (Auto vs fixed provider). */
function pcHubRoutePrefsPatch(providerValue) {
  if (providerValue === "__auto__") {
    return {
      route_mode: "auto",
      fixed_provider: null,
      fixed_model_id: null,
      content_route: true,
      phase_routing: true,
      decide_provider: "jev",
    };
  }
  return {
    route_mode: "fixed",
    fixed_provider: providerValue,
    content_route: false,
    phase_routing: false,
  };
}

// Shared chat history (daemon-backed; same file Vault Tk / PC-Notes read and
// write directly on-disk). Free/ungated, same as /v1/quickask/*. Hub persists
// each completed Ask turn with source "hub" so a chat started in Hub shows up
// in Vault's Chats rail / PC-Notes, and loads whichever chat is already
// active there when the panel opens.
async function pcHubChatHistoryList() {
  try {
    const res = await pcHubVaultFetch("/v1/chat/history", {});
    if (!res.ok) return null;
    return await res.json();
  } catch (_) {
    return null;
  }
}

async function pcHubChatHistorySearch(query, limit) {
  const q = String(query || "").trim();
  if (!q) return [];
  try {
    const lim = Math.max(1, Math.min(Number(limit) || 40, 100));
    const res = await pcHubVaultFetch(
      `/v1/chat/history/search?q=${encodeURIComponent(q)}&limit=${lim}`,
      {}
    );
    if (!res.ok) return [];
    const data = await res.json();
    return (data && Array.isArray(data.chats) && data.chats) || [];
  } catch (_) {
    return [];
  }
}

async function pcHubChatHistoryGet(chatId) {
  if (!chatId) return null;
  try {
    const res = await pcHubVaultFetch(`/v1/chat/history/${encodeURIComponent(chatId)}`, {});
    if (!res.ok) return null;
    const data = await res.json();
    return (data && data.chat) || null;
  } catch (_) {
    return null;
  }
}

async function pcHubChatHistoryUpsert(chatId, patch) {
  if (!chatId) return null;
  try {
    const res = await pcHubVaultFetch(`/v1/chat/history/${encodeURIComponent(chatId)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    if (!res.ok) return null;
    const data = await res.json();
    return (data && data.chat) || null;
  } catch (_) {
    return null;
  }
}

async function pcHubChatHistoryArchive(chatId, archived) {
  if (!chatId) return false;
  try {
    const res = await pcHubVaultFetch(
      `/v1/chat/history/${encodeURIComponent(chatId)}/${archived ? "archive" : "unarchive"}`,
      { method: "POST" }
    );
    return res.ok;
  } catch (_) {
    return false;
  }
}

async function pcHubChatHistoryDelete(chatId) {
  if (!chatId) return false;
  try {
    const res = await pcHubVaultFetch(`/v1/chat/history/${encodeURIComponent(chatId)}`, { method: "DELETE" });
    return res.ok;
  } catch (_) {
    return false;
  }
}

// Returns { filename, markdown } | null — caller builds the Blob/download
// (same pattern as vincent-agent.js zipMedia), no new export mechanism here.
async function pcHubChatHistoryExport(chatId) {
  if (!chatId) return null;
  try {
    const res = await pcHubVaultFetch(`/v1/chat/history/${encodeURIComponent(chatId)}/export`, {});
    if (!res.ok) return null;
    return await res.json();
  } catch (_) {
    return null;
  }
}

// Returns { blob, filename } | { empty: true } | null — Vault zips every chat
// as markdown (active + archived/). Save As on the Hub side.
async function pcHubChatHistoryExportAll() {
  try {
    const res = await pcHubVaultFetch("/v1/chat/history/export-all", {});
    if (res.status === 404) return { empty: true };
    if (!res.ok) return null;
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") || "";
    const m = /filename="?([^";]+)"?/i.exec(cd);
    return {
      blob,
      filename: (m && m[1]) || "powercore-chats.zip",
    };
  } catch (_) {
    return null;
  }
}

// Shared ui.json (Vault sash + Hub): show_thinking, upsell_toasts.enabled.
// Daemon ChatUiPrefsBody accepts those fields only from Hub.
async function pcHubChatUiPrefsGet() {
  try {
    const res = await pcHubVaultFetch("/v1/chat/ui", {});
    if (!res.ok) return null;
    const data = await res.json();
    return (data && data.prefs) || null;
  } catch (_) {
    return null;
  }
}

async function pcHubChatUiPrefsPut(patch) {
  try {
    const res = await pcHubVaultFetch("/v1/chat/ui", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    if (!res.ok) return null;
    const data = await res.json();
    return (data && data.prefs) || null;
  } catch (_) {
    return null;
  }
}

async function pcHubRotatorPrefsPut(patch) {
  try {
    const res = await pcHubVaultFetch("/v1/rotator/prefs", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    if (!res.ok) return null;
    const data = await res.json();
    return (data && data.prefs) || null;
  } catch (_) {
    return null;
  }
}

/** General Vault capture (non-LLM / security API keys). Never throws; never returns full value. */
async function pcHubVaultCaptureSecret(payload) {
  let org = (payload && payload.org) || null;
  if (!org && typeof pcHubGetSettings === "function") {
    try {
      const settings = await pcHubGetSettings();
      org = (settings && settings.organizationName) || null;
    } catch (_) {
      org = null;
    }
  }
  const body = {
    value: (payload && payload.value) || "",
    key: (payload && (payload.key_name || payload.key)) || null,
    page_url: (payload && payload.page_url) || null,
    project: (payload && payload.project) || "default",
    secret_type: (payload && payload.secret_type) || "api_key",
    tags: (payload && payload.tags) || ["api_key"],
    endpoint: (payload && payload.endpoint) || null,
    overwrite: payload && payload.overwrite === false ? false : true,
    allow_value_duplicate: payload && payload.allow_value_duplicate === false ? false : true,
    auto_project: payload && payload.auto_project === false ? false : true,
    org: org || null,
  };
  try {
    const res = await pcHubVaultFetch(
      "/v1/secrets/capture",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
      PC_HUB_VAULT_TIMEOUT_MS
    );
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = data.detail && typeof data.detail === "object" ? data.detail : data;
      return {
        ...detail,
        ok: false,
        error: (detail && detail.error) || data.error || `HTTP ${res.status}`,
      };
    }
    const out = data && typeof data === "object" ? data : { ok: true };
    if (out.key && !out.key_name) out.key_name = out.key;
    return out;
  } catch (e) {
    return { ok: false, error: (e && e.message) || "request failed" };
  }
}

/** Metadata-only secret list (never includes bodies). */
async function pcHubVaultListSecrets(project) {
  try {
    const q = project ? `?project=${encodeURIComponent(project)}` : "";
    const res = await pcHubVaultFetch(`/v1/secrets${q}`, {}, PC_HUB_VAULT_TIMEOUT_MS);
    if (!res.ok) return { ok: false, secrets: [], error: `HTTP ${res.status}` };
    const data = await res.json().catch(() => ({}));
    const secrets = Array.isArray(data.secrets) ? data.secrets : [];
    return {
      ok: true,
      secrets: secrets.map((s) => ({
        id: s.id,
        key_name: s.key_name || s.key,
        project: s.project,
        tags: s.tags || [],
        endpoint: s.endpoint || null,
        provider: null,
      })),
    };
  } catch (e) {
    return { ok: false, secrets: [], error: (e && e.message) || "request failed" };
  }
}

/** Reveal one secret body by key name (or id). Caller must not put the value in chat. */
async function pcHubVaultRevealByKeyName(keyName) {
  const want = String(keyName || "")
    .trim()
    .toUpperCase()
    .replace(/-/g, "_");
  if (!want) return null;
  const listed = await pcHubVaultListSecrets();
  if (!listed.ok) return null;
  const hit =
    listed.secrets.find((s) => String(s.key_name || "").toUpperCase() === want) ||
    listed.secrets.find((s) => String(s.id || "") === String(keyName || "").trim());
  if (!hit || !hit.id) return null;
  try {
    const res = await pcHubVaultFetch(
      `/v1/secrets/${encodeURIComponent(hit.id)}/reveal`,
      { method: "POST" },
      PC_HUB_VAULT_TIMEOUT_MS
    );
    if (!res.ok) return null;
    const data = await res.json().catch(() => ({}));
    const value = data.value || data.secret || data.body || null;
    return typeof value === "string" && value ? value : null;
  } catch (_) {
    return null;
  }
}

/** Raise the Vault tray (optional tab: secrets | models | ask | feeds | products). */
async function pcHubShowVault(tab) {
  try {
    const q = tab ? `?tab=${encodeURIComponent(tab)}` : "";
    const res = await pcHubVaultFetch(`/v1/ui/show-vault${q}`, { method: "POST" }, PC_HUB_VAULT_TIMEOUT_MS);
    if (!res.ok) return { ok: false, error: `HTTP ${res.status}` };
    const data = await res.json().catch(() => ({}));
    return { ok: true, ...(data && typeof data === "object" ? data : {}) };
  } catch (e) {
    return { ok: false, error: (e && e.message) || "request failed" };
  }
}
