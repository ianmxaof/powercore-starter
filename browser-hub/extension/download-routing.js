// Neutral download-path + filename helpers. No site-brand or adult-site path
// seeds — routes everything under a single generic "PowerCore Hub" folder.

function pcHubSanitizeSegment(name, fallback) {
  const cleaned = String(name || "")
    .replace(/[\\/:*?"<>|]+/g, "_")
    .replace(/\s+/g, " ")
    .trim();
  return cleaned || fallback;
}

function pcHubDateStamp(date) {
  const d = date || new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

const PC_HUB_MAX_FILENAME = 120;

function pcHubFilenameFromUrl(url, index) {
  try {
    const u = new URL(url);
    // data:/blob: URLs have no usable path — the "pathname" would be the whole
    // (potentially huge) payload, which chrome.downloads.download() will reject
    // and would also blow up ZIP entry names.
    if (u.protocol === "data:" || u.protocol === "blob:") return `item-${index}`;
    const base = u.pathname.split("/").filter(Boolean).pop() || `item-${index}`;
    const name = pcHubSanitizeSegment(decodeURIComponent(base), `item-${index}`);
    return name.length > PC_HUB_MAX_FILENAME ? name.slice(0, PC_HUB_MAX_FILENAME) : name;
  } catch (_) {
    return `item-${index}`;
  }
}

// chrome.downloads.download()'s `filename` is always relative to the
// browser's single Downloads root — there is no API to target an arbitrary
// filesystem path, and this helper deliberately doesn't accept one. Strips
// "..", leading slashes, and anything that would look like a drive letter
// once pcHubSanitizeSegment replaces ":" — defense in depth on top of
// Chrome's own rejection of path traversal in download filenames.
function pcHubSanitizeFolder(input) {
  const fallback = "PowerCore Hub";
  if (!input) return fallback;
  const segments = String(input)
    .replace(/\\/g, "/")
    .split("/")
    .map((s) => pcHubSanitizeSegment(s, ""))
    .filter((s) => s && s !== "." && s !== "..");
  return segments.length ? segments.join("/") : fallback;
}

// Builds a relative path chrome.downloads.download() will create under the
// browser's default Downloads folder, e.g. "PowerCore Hub/2026-09-30/foo.png".
function pcHubRoutedPath(filename, folder, date) {
  return `${pcHubSanitizeFolder(folder)}/${pcHubDateStamp(date)}/${filename}`;
}

const PC_HUB_DOC_FALLBACK_DOMAIN = "vincent-chats";
const PC_HUB_MAX_TITLE_STEM = 100;

/**
 * Hostname → stable document folder key (strip www.; registrable label).
 * github.com / www.github.com / gist.github.com → "github"
 * localhost / IPs kept as sanitized host.
 */
function pcHubDomainFolderKey(urlOrHost) {
  let host = String(urlOrHost || "").trim().toLowerCase();
  if (!host) return PC_HUB_DOC_FALLBACK_DOMAIN;
  try {
    if (/^https?:\/\//i.test(host) || host.includes("/")) {
      host = new URL(host).hostname.toLowerCase();
    }
  } catch (_) {
    host = host.split("/")[0];
  }
  host = host.replace(/^www\./, "").replace(/\.$/, "");
  if (!host) return PC_HUB_DOC_FALLBACK_DOMAIN;
  if (/^\d{1,3}(\.\d{1,3}){3}$/.test(host) || host === "localhost") {
    return pcHubSanitizeSegment(host, PC_HUB_DOC_FALLBACK_DOMAIN).toLowerCase();
  }
  const parts = host.split(".").filter(Boolean);
  if (parts.length >= 2) {
    // eTLD+1 style label: take the registrable name (second-to-last), not CDN leaves.
    const label = parts[parts.length - 2];
    return pcHubSanitizeSegment(label, PC_HUB_DOC_FALLBACK_DOMAIN).toLowerCase() || PC_HUB_DOC_FALLBACK_DOMAIN;
  }
  return pcHubSanitizeSegment(host, PC_HUB_DOC_FALLBACK_DOMAIN).toLowerCase() || PC_HUB_DOC_FALLBACK_DOMAIN;
}

/** First http(s) URL in message list, else "". */
function pcHubFirstHttpUrlInMessages(messages) {
  const list = Array.isArray(messages) ? messages : [];
  const re = /https?:\/\/[^\s<>"'）)\]]+/gi;
  for (const msg of list) {
    const content = msg && typeof msg === "object" ? String(msg.content || "") : String(msg || "");
    const m = content.match(re);
    if (m && m[0]) {
      return m[0].replace(/[.,;:!?]+$/g, "");
    }
  }
  return "";
}

/**
 * Domain key for a chat export: explicit page/origin URL → else first link in
 * messages → else vincent-chats.
 */
function pcHubChatExportDomainKey(chat) {
  const c = chat && typeof chat === "object" ? chat : {};
  const explicit = c.pageUrl || c.originUrl || c.page_url || c.origin_url || "";
  if (explicit) return pcHubDomainFolderKey(explicit);
  const fromMsgs = pcHubFirstHttpUrlInMessages(c.messages);
  if (fromMsgs) return pcHubDomainFolderKey(fromMsgs);
  return PC_HUB_DOC_FALLBACK_DOMAIN;
}

/**
 * Filesystem-safe leaf stem from Vincent Previous-conversations title
 * (Pattern A "Topic — id" / Pattern B sentence). Preserves em dash as " - ".
 */
function pcHubExportTitleStem(title, fallback) {
  let t = String(title || "")
    .replace(/\u2014/g, " - ")
    .replace(/\u2013/g, "-")
    .replace(/[\\/:*?"<>|]+/g, "-")
    .replace(/\s+/g, " ")
    .trim();
  // Strip trailing dots/spaces/dashes left by illegal-char replacement (? → -).
  t = t.replace(/[.\s-]+$/g, "").trim();
  if (!t || /^new chat$/i.test(t)) t = String(fallback || "chat");
  if (t.length > PC_HUB_MAX_TITLE_STEM) t = t.slice(0, PC_HUB_MAX_TITLE_STEM).trim();
  return t || "chat";
}

/**
 * LOCKED export numeric id: first 8 hex digits of the chat id (dashes
 * ignored) read as a base-16 integer, printed in decimal (≤10 digits).
 * Non-hex ids → FNV-1a 32-bit of the id string. No id at all → "0".
 */
function pcHubExportNumericId(chatId) {
  const raw = String(chatId == null ? "" : chatId).trim();
  if (!raw) return "0";
  const hex = raw.replace(/-/g, "");
  if (/^[0-9a-f]{8,}$/i.test(hex)) return String(parseInt(hex.slice(0, 8), 16));
  let h = 0x811c9dc5;
  for (let i = 0; i < raw.length; i++) {
    h ^= raw.charCodeAt(i);
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return String(h >>> 0);
}

/**
 * LOCKED export timestamp: chat `updatedAt` (ISO string / epoch ms) in UTC as
 * `YYYYMMDD-HHMM`; if absent or unparseable, the export time (`now`) in UTC.
 */
function pcHubExportTimestamp(updatedAt, now) {
  let d = null;
  if (updatedAt != null && updatedAt !== "") {
    const t = typeof updatedAt === "number" ? updatedAt : Date.parse(String(updatedAt));
    if (Number.isFinite(t)) d = new Date(t);
  }
  if (!d || Number.isNaN(d.getTime())) d = now instanceof Date ? now : new Date();
  const p = (n) => String(n).padStart(2, "0");
  return (
    `${d.getUTCFullYear()}${p(d.getUTCMonth() + 1)}${p(d.getUTCDate())}` +
    `-${p(d.getUTCHours())}${p(d.getUTCMinutes())}`
  );
}

/**
 * THE single basename builder for Vincent chat exports (Export click, Save As
 * suggestedName, domain-sorted Downloads path):
 *   `{sanitizedRailTitle}__{numericId}_{YYYYMMDD-HHMM}.md`
 * Title sources are tried in order (rail title first); UUID-looking or
 * `download` stems are skipped; if every source fails the stem is `chat` —
 * still with id + timestamp, so the leaf can never be bare `download.md`.
 * opts: { titles: [...], title, chatId, chat, updatedAt, now, ext }
 */
function pcHubExportLeaf(opts) {
  const o = opts && typeof opts === "object" ? opts : {};
  const chat = o.chat && typeof o.chat === "object" ? o.chat : {};
  const sources = Array.isArray(o.titles) ? o.titles.slice() : [];
  if (o.title != null) sources.push(o.title);
  let stem = "";
  for (const c of sources) {
    const s = String(c == null ? "" : c).trim();
    if (!s || pcHubLooksLikeUuidStem(s)) continue;
    const cand = pcHubExportTitleStem(s, "");
    // pcHubExportTitleStem maps empty / "New chat" to "chat" — treat as no title.
    if (!cand || /^(download|chat)$/i.test(cand) || pcHubLooksLikeUuidStem(cand)) continue;
    stem = cand;
    break;
  }
  if (!stem) stem = "chat";
  const id = pcHubExportNumericId(o.chatId != null ? o.chatId : chat.id);
  const ts = pcHubExportTimestamp(o.updatedAt != null ? o.updatedAt : chat.updatedAt, o.now);
  const ext = String(o.ext || "md").replace(/^\./, "").toLowerCase() || "md";
  return `${stem}__${id}_${ts}.${ext}`;
}

/**
 * Relative Downloads path for a Vincent chat document export.
 * When sortByDomain: `{base}/{domainKey}/{title}__{id}_{ts}.md`
 * When off: falls back to dated media-style `pcHubRoutedPath`.
 * Never returns absolute / drive / `..` paths.
 */
function pcHubDocumentExportPath(opts) {
  const o = opts && typeof opts === "object" ? opts : {};
  const base = pcHubSanitizeFolder(o.baseFolder || o.downloadFolder || "PowerCore Hub");
  const leaf =
    o.leaf ||
    pcHubExportLeaf({
      titles: Array.isArray(o.titles) ? o.titles : undefined,
      title: o.title,
      chat: o.chat,
      chatId: o.chatId,
      updatedAt: o.updatedAt,
      now: o.date || o.now,
      ext: o.ext,
    });
  if (o.sortByDomain === false) {
    return pcHubRoutedPath(leaf, base, o.date);
  }
  const domain = pcHubSanitizeSegment(
    o.domainKey || pcHubChatExportDomainKey(o.chat) || PC_HUB_DOC_FALLBACK_DOMAIN,
    PC_HUB_DOC_FALLBACK_DOMAIN
  );
  const rel = `${base}/${domain}/${leaf}`;
  // Defense: reject anything that still looks absolute after sanitize.
  if (/^[a-zA-Z]:/.test(rel) || rel.startsWith("/") || rel.includes("..")) {
    return `${base}/${PC_HUB_DOC_FALLBACK_DOMAIN}/${leaf}`;
  }
  return rel;
}

/**
 * Chrome quirk: chrome.downloads.download({ url: blob:…, filename }) often
 * ignores `filename` and names the file after the blob UUID. Data URLs honor
 * `filename`. Prefer this for text/markdown exports.
 */
function pcHubMarkdownDataUrl(text) {
  return "data:text/markdown;charset=utf-8," + encodeURIComponent(String(text ?? ""));
}

/** True when a stem looks like a chat/blob UUID (never use as the export leaf). */
function pcHubLooksLikeUuidStem(name) {
  const s = String(name || "")
    .replace(/\.md$/i, "")
    .trim();
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(s)) return true;
  // Truncated blob UUID forms Chrome sometimes surfaces (4+ segments).
  if (/^[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(s)) return true;
  return false;
}

/**
 * Small blobs → data URL (filename sticks). Larger → blob URL (caller may still
 * see UUID names — prefer File System Access for big zips).
 */
async function pcHubDownloadUrlForBlob(blob, mimeHint) {
  const type = (blob && blob.type) || mimeHint || "application/octet-stream";
  const size = blob && typeof blob.size === "number" ? blob.size : 0;
  const MAX_DATA = 1_500_000;
  if (blob && size > 0 && size <= MAX_DATA) {
    try {
      const bytes = new Uint8Array(await blob.arrayBuffer());
      let binary = "";
      const chunk = 0x8000;
      for (let i = 0; i < bytes.length; i += chunk) {
        binary += String.fromCharCode.apply(null, bytes.subarray(i, Math.min(i + chunk, bytes.length)));
      }
      return { url: `data:${type};base64,${btoa(binary)}`, revoke: null };
    } catch (_) {
      /* fall through */
    }
  }
  const url = URL.createObjectURL(blob);
  return { url, revoke: () => URL.revokeObjectURL(url) };
}

if (typeof globalThis !== "undefined") {
  Object.assign(globalThis, {
    pcHubSanitizeSegment,
    pcHubDateStamp,
    pcHubFilenameFromUrl,
    pcHubSanitizeFolder,
    pcHubRoutedPath,
    pcHubDomainFolderKey,
    pcHubFirstHttpUrlInMessages,
    pcHubChatExportDomainKey,
    pcHubExportTitleStem,
    pcHubExportNumericId,
    pcHubExportTimestamp,
    pcHubExportLeaf,
    pcHubDocumentExportPath,
    pcHubMarkdownDataUrl,
    pcHubLooksLikeUuidStem,
    pcHubDownloadUrlForBlob,
    PC_HUB_DOC_FALLBACK_DOMAIN,
  });
}
