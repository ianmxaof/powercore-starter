// Shared page-media scanner — injected on demand (chrome.scripting.executeScript)
// ahead of content-scan.js (Gallery) and page-tools.js (Vincent jobs), and
// required directly by the node tests for its pure helpers.
//
// Generic techniques only, ported from the internal gallery capture: shadow-DOM
// walk, srcset/<picture> best pick, lazy-load attributes, thumb→full URL
// heuristics, <canvas> export, <video> source scoring, og/twitter meta,
// JSON-LD VideoObject, resource-timing sweep (incl. HLS/DASH manifests),
// CSS background-image, same-origin detail-page links, and user URL rules.
// No per-site branches.

(function (g) {
  const LAZY_IMG_ATTRS = [
    "data-src",
    "data-lazy-src",
    "data-original",
    "data-zoom-src",
    "data-orig-file",
    "data-large",
    "data-full",
    "data-image",
    "data-href",
    "data-url",
    "data-big",
    "data-fullsrc",
    "data-hires",
    "data-highres",
    "data-hi-res",
    "data-master",
    "data-1024",
    "data-2048",
  ];

  const LAZY_VIDEO_ATTRS = [
    "data-src",
    "data-mp4",
    "data-video",
    "data-video-src",
    "data-video-url",
    "data-url",
    "data-file",
    "data-original",
    "data-hls",
    "data-hls-url",
    "data-dash",
    "data-stream",
  ];

  const IMAGE_EXT_RE = /\.(jpe?g|png|gif|webp|avif|bmp)(\?|#|$)/i;
  const VIDEO_EXT_RE = /\.(mp4|webm|mov|m4v|mkv|ogv|m3u8|mpd)(\?|#|$)/i;
  const MANIFEST_RE = /\.(m3u8|mpd)(\?|#|$)/i;
  const PX_THUMB_RE = /_\d+px\.(jpe?g|png|webp|gif|avif)(\?|#|$)/i;
  // Tracking noise stripped for gallery/collected identity — not size/crop params (those are real variants).
  const DEDUPE_TRACKING_PARAMS = new Set([
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid", "si", "feature", "ref_src", "ref_url",
  ]);
  // executeScript results and chrome.storage both choke on huge strings.
  const MAX_DATA_URL = 4 * 1024 * 1024;
  const MAX_HTTP_URL = 8000;
  const MAX_CANVAS_DATA_URL = 1024 * 1024;

  /**
   * Stable key for "same media / same page" dedupe across scan frames and Collected.
   * Strips hash + common trackers; http/https and www. collapse together. Size params stay.
   */
  function dedupeKey(url) {
    if (!url || typeof url !== "string") return "";
    if (url.startsWith("data:") || url.startsWith("blob:")) return url.slice(0, 400);
    try {
      const u = new URL(url);
      if (u.protocol !== "http:" && u.protocol !== "https:") return url.slice(0, 400);
      const host = u.hostname.toLowerCase().replace(/^www\./, "").replace(/\.$/, "");
      let path = u.pathname || "/";
      if (path.length > 1) path = path.replace(/\/+$/, "");
      const params = new URLSearchParams(u.search);
      for (const k of Array.from(params.keys())) {
        const lk = k.toLowerCase();
        if (lk.startsWith("utm_") || DEDUPE_TRACKING_PARAMS.has(lk)) params.delete(k);
      }
      const pairs = Array.from(params.entries()).sort((a, b) => a[0].localeCompare(b[0]) || a[1].localeCompare(b[1]));
      const qs = new URLSearchParams(pairs).toString();
      const port =
        u.port && !((u.protocol === "https:" && u.port === "443") || (u.protocol === "http:" && u.port === "80"))
          ? ":" + u.port
          : "";
      return ("https://" + host + port + path + (qs ? "?" + qs : "")).slice(0, 400);
    } catch (_) {
      return String(url).slice(0, 400);
    }
  }

  /** Gallery category for filter/sort: image | video | article | other. */
  function itemCategory(item) {
    const t = String((item && item.type) || "").toLowerCase();
    if (t === "video") return "video";
    if (t === "image") return "image";
    if (t === "article" || t === "page" || t === "link") return "article";
    const src = (item && item.src) || "";
    if (item && item.stream) return "video";
    if (src && VIDEO_EXT_RE.test(src)) return "video";
    if (src && (IMAGE_EXT_RE.test(src) || /^data:image\//i.test(src))) return "image";
    if (src && /^https?:/i.test(src) && isLikelyHtmlPageUrl(src)) return "article";
    return "other";
  }

  function absUrl(u, base) {
    try {
      return new URL(u, base).href;
    } catch (_) {
      return "";
    }
  }

  function pathOf(url) {
    try {
      return new URL(url).pathname.toLowerCase();
    } catch (_) {
      return String(url || "").split(/[?#]/)[0].toLowerCase();
    }
  }

  function extOf(url) {
    if (/^data:image\/(png|jpe?g|webp|gif)/i.test(url)) return url.slice(11, url.indexOf(";")).replace("jpeg", "jpg");
    const m = pathOf(url).match(/\.([a-z0-9]{2,5})$/);
    return m ? m[1] : "";
  }

  function bestUrlFromSrcset(srcset) {
    if (!srcset || !String(srcset).trim()) return "";
    let best = "";
    let bestScore = 0;
    String(srcset)
      .split(/,\s+|,(?=\S+\s+\d)/)
      .map((s) => s.trim())
      .filter(Boolean)
      .forEach((part) => {
        const w = part.match(/^(\S+)\s+(\d+)w$/i);
        if (w) {
          if (+w[2] > bestScore) [bestScore, best] = [+w[2], w[1]];
          return;
        }
        const x = part.match(/^(\S+)\s+(\d+(?:\.\d+)?)x$/i);
        if (x) {
          if (parseFloat(x[2]) * 10000 > bestScore) [bestScore, best] = [parseFloat(x[2]) * 10000, x[1]];
          return;
        }
        const first = part.split(/\s+/)[0];
        if (first && !best) best = first;
      });
    return best;
  }

  /** Prefer URLs that look full-size; penalize common thumb/preview paths. */
  function scoreImageUrl(u) {
    if (!u) return -99999;
    if (u.startsWith("data:")) return -1000;
    const s = u.toLowerCase();
    let score = 0;
    if (s.includes("thumb")) score -= 35;
    if (s.includes("/small/") || s.includes("_small")) score -= 30;
    if (s.includes("preview") || s.includes("/mini/")) score -= 25;
    if (/_s\.(jpe?g|png|gif|webp)/i.test(s)) score -= 20;
    if (s.includes("avatar") || s.includes("icon")) score -= 15;
    if (PX_THUMB_RE.test(s)) score -= 55;
    if (/\/full\//.test(s) || s.includes("original")) score += 30;
    score += Math.min(s.length, 240) / 12;
    return score;
  }

  /** Prefer full-quality video (manifests, 1080p, "full") over previews and tiny progressive files. */
  function scoreVideoUrl(u) {
    const s = (u || "").toLowerCase();
    if (s.startsWith("blob:") || s.startsWith("data:")) return -500;
    let sc = 0;
    if (/\.m3u8(\?|$)/.test(s)) sc += 130;
    if (/\.mpd(\?|$)/.test(s)) sc += 125;
    if (s.includes("master") && s.includes(".m3u8")) sc += 35;
    if (/[\/._-]full[._-]/.test(s) || /\/full\//.test(s)) sc += 55;
    if (s.includes("2160") || s.includes("4k")) sc += 45;
    if (s.includes("1440")) sc += 40;
    if (s.includes("1080")) sc += 35;
    if (s.includes("720")) sc += 18;
    if (s.includes("thumb")) sc -= 38;
    if (s.includes("preview") || s.includes("teaser")) sc -= 35;
    if (s.includes("sample")) sc -= 15;
    if (s.includes("snippet") || s.includes("clip")) sc -= 25;
    if (/\.webp(\?|$)/.test(s)) sc -= 120;
    if (/x240|_240_|\/240\/|\b240p\b/.test(s)) sc -= 75;
    if (/\b360p\b|x360|_360_/.test(s)) sc -= 55;
    if (/\b480p\b/.test(s)) sc -= 35;
    sc += Math.min(s.length, 240) / 24;
    return sc;
  }

  /** Common thumb→full URL rewrites. Safe no-ops when not applicable. */
  function heuristicUpgrade(u) {
    if (!u || !/^https?:/i.test(u)) return u;
    return u
      .replace(/\/thumbs?\//i, "/images/")
      .replace(/_thumb\./i, ".")
      .replace(/([?&])(w|width)=\d+&?/gi, "$1")
      .replace(/[?&]$/, "");
  }

  /** …/name_300px.jpg → …/name.jpg */
  function upgradePixelWidthThumb(url) {
    try {
      const u = new URL(url);
      if (!PX_THUMB_RE.test(u.pathname)) return url;
      u.pathname = u.pathname.replace(/_\d+px(\.(?:jpe?g|png|webp|gif|avif))$/i, "$1");
      return u.href;
    } catch (_) {
      return url;
    }
  }

  // preferred: URLs the page itself declares as the largest variant (srcset / <picture>).
  function bestUrlFromCandidates(candidates, base, preferred) {
    const pref = new Set(Array.from(preferred || [], (u) => absUrl(u, base)));
    const seen = new Set();
    const uniq = [];
    for (const raw of candidates) {
      if (!raw || typeof raw !== "string") continue;
      const u = raw.startsWith("data:") ? raw : absUrl(raw.trim(), base);
      if (!u || seen.has(u)) continue;
      seen.add(u);
      uniq.push(u);
    }
    for (const u of uniq.slice()) {
      const h = heuristicUpgrade(u);
      if (h && !seen.has(h)) {
        seen.add(h);
        uniq.push(h);
      }
    }
    let best = "";
    let bestScore = -99999;
    for (const u of uniq) {
      const sc = scoreImageUrl(u) + (pref.has(u) ? 25 : 0);
      if (sc > bestScore) [bestScore, best] = [sc, u];
    }
    return best;
  }

  /** True for direct image files, including forum attachment URLs with no trailing extension. */
  function isLikelyDirectImageUrl(url) {
    if (!url) return false;
    const p = pathOf(url);
    if (IMAGE_EXT_RE.test(p)) return true;
    if (/\/attachments\//.test(p) && /-(?:jpe?g|png|gif|webp|avif|bmp)\.\d+\/?$/.test(p)) return true;
    return false;
  }

  /** URLs that look like a video *page* (HTML) rather than a media file. */
  function isLikelyHtmlPageUrl(url, pageHref) {
    if (!url || typeof url !== "string") return true;
    if (url.startsWith("blob:") || url.startsWith("data:")) return false;
    if (!/^https?:\/\//i.test(url)) return true;
    try {
      const p = new URL(url);
      if (pageHref && p.href.split("#")[0] === String(pageHref).split("#")[0]) return true;
      const path = p.pathname.replace(/\/+$/g, "") || "/";
      if (VIDEO_EXT_RE.test(path)) return false;
      return /\/videos?\/[^/]+$/i.test(path) || /\/embed\/[^/]+$/i.test(path) || /\/watch\/[^/]+$/i.test(path) || /^\/v\/[^/]+$/i.test(path);
    } catch (_) {
      return true;
    }
  }

  function hostMatchesRule(host, domain) {
    const h = String(host || "").toLowerCase();
    const d = String(domain || "").toLowerCase().replace(/^www\./, "");
    return !!d && (h === d || h.endsWith("." + d));
  }

  /** User URL rules: { domain, mode: "regex"|"text", replaceFrom, replaceTo, enabled }. */
  function applyUrlRules(url, rules, host) {
    if (!url || !Array.isArray(rules)) return url;
    let next = url;
    for (const r of rules) {
      if (!r || r.enabled === false || !hostMatchesRule(host, r.domain)) continue;
      try {
        next =
          r.mode === "regex"
            ? next.replace(new RegExp(String(r.replaceFrom || ""), "i"), String(r.replaceTo || ""))
            : next.split(String(r.replaceFrom || "")).join(String(r.replaceTo || ""));
      } catch (_) {}
    }
    return next;
  }

  /** Spot thumb-URL patterns in a sample and offer rules the user can save per host. */
  function suggestUrlRules(urls) {
    const sample = Array.from(new Set(urls || [])).slice(0, 400);
    const out = [];
    if (sample.some((u) => PX_THUMB_RE.test(u))) {
      out.push({ label: "Remove _NNNpx thumbnail suffix", mode: "regex", replaceFrom: "_\\d+px(\\.(?:jpe?g|png|webp|gif|avif)(?:\\?.*)?)$", replaceTo: "$1" });
    }
    if (sample.some((u) => /\/thumbs?\//i.test(u))) {
      out.push({ label: "Replace /thumb/ or /thumbs/ with /images/", mode: "regex", replaceFrom: "\\/thumbs?\\/", replaceTo: "/images/" });
    }
    if (sample.some((u) => /\/small\/|_small\./i.test(u))) {
      out.push({ label: "Drop small-size marker", mode: "regex", replaceFrom: "(?:\\/small\\/|_small\\.)", replaceTo: "/" });
    }
    return out;
  }

  function decodeHtmlAttr(s) {
    return String(s || "")
      .replace(/&amp;/g, "&")
      .replace(/&quot;/g, '"')
      .replace(/&#39;|&#x27;/g, "'")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">");
  }

  /**
   * Fetched detail-page HTML → its primary media URL: og:video / <video> first,
   * then og:image / twitter:image / image_src / JSON "image" / a main-looking <img>.
   * Returns { url, type } or null.
   */
  function parseDetailPageMedia(html, pageUrl) {
    if (!html || typeof html !== "string") return null;
    const match = (re) => {
      const m = html.match(re);
      return m && m[1] ? decodeHtmlAttr(m[1].trim()) : "";
    };
    const fix = (u) => {
      if (!u) return "";
      if (u.startsWith("//")) return "https:" + u;
      const a = absUrl(u, pageUrl);
      return /^https?:\/\//i.test(a) ? a : "";
    };
    const video = fix(
      match(/property=["']og:video:secure_url["'][^>]*content=["']([^"']+)["']/i) ||
        match(/property=["']og:video:url["'][^>]*content=["']([^"']+)["']/i) ||
        match(/property=["']og:video["'][^>]*content=["']([^"']+)["']/i) ||
        match(/<video[^>]+src=["']([^"']+\.(?:mp4|webm|m4v|m3u8)[^"']*)["']/i) ||
        match(/<source[^>]+src=["']([^"']+\.(?:mp4|webm|m4v|m3u8)[^"']*)["']/i)
    );
    if (video && !isLikelyHtmlPageUrl(video, pageUrl)) return { url: video, type: "video" };
    const image = fix(
      match(/property=["']og:image(?::url)?["'][^>]*content=["']([^"']+)["']/i) ||
        match(/content=["']([^"']+)["'][^>]*property=["']og:image["']/i) ||
        match(/name=["']twitter:image(?::src)?["'][^>]*content=["']([^"']+)["']/i) ||
        match(/<link[^>]+rel=["']image_src["'][^>]*href=["']([^"']+)["']/i) ||
        match(/"image"\s*:\s*"([^"]+\.(?:jpe?g|png|gif|webp)[^"]*)"/i) ||
        match(
          /<img[^>]+(?:class|id)=["'][^"']*(?:static|media|full|main|photo|large|content|picture|wp-image|attachment|original|size-full)[^"']*["'][^>]*src=["']([^"']+\.(?:jpe?g|png|gif|webp)[^"']*)["']/i
        ) ||
        match(/<img[^>]+src=["']([^"']+\.(?:jpe?g|png|gif|webp)[^"']*)["'][^>]*(?:class|id)=["'][^"']*(?:static|media|full|main|photo|large|content)[^"']*["']/i)
    );
    return image ? { url: image, type: "image" } : null;
  }

  // ------------------------------------------------------------------ DOM scan

  function walkElements(node, cb) {
    if (!node) return;
    if (node.nodeType === 1) {
      try {
        cb(node);
      } catch (_) {}
      if (node.shadowRoot) walkElements(node.shadowRoot, cb);
    }
    for (let c = node.firstElementChild; c; c = c.nextElementSibling) walkElements(c, cb);
  }

  /** Same-origin link near a thumb that points at an HTML detail page (not a raw file). */
  function findDetailLink(el, loc) {
    const ok = (a) => {
      if (!a || !a.href) return false;
      try {
        const u = new URL(a.href, loc.href);
        return /^https?:$/.test(u.protocol) && u.origin === loc.origin && !isLikelyDirectImageUrl(u.href) && u.href.split("#")[0] !== loc.href.split("#")[0] && u.pathname.length >= 2;
      } catch (_) {
        return false;
      }
    };
    const wrap = el.closest && el.closest("a[href]");
    if (wrap) return ok(wrap) ? wrap.href.split("#")[0] : "";
    let node = el.parentElement;
    // Sibling links in card grids, but stop climbing once the card holds more than one image.
    for (let d = 0; d < 4 && node; d++) {
      if (node.querySelectorAll("img").length > 1) break;
      const a = node.querySelector("a[href]");
      if (ok(a)) return a.href.split("#")[0];
      node = node.parentElement;
    }
    return "";
  }

  /**
   * Scan the current document. opts: { minSize=48, rules=[], maxItems=800,
   * resourceImages=28, background=true, canvas=true, links=true }.
   * Returns { pageUrl, pageTitle, items, suggestions }.
   */
  function scanDocument(doc, opts) {
    const o = opts || {};
    const win = doc.defaultView || g;
    const loc = win.location;
    const pageHref = loc.href;
    const host = loc.hostname;
    const minSize = o.minSize == null ? 48 : o.minSize;
    const maxItems = o.maxItems || 800;
    const rules = o.rules || [];
    const items = [];
    const seen = new Set();
    const rawCandidates = [];

    function add(type, url, info) {
      if (!url || items.length >= maxItems) return;
      if (/^https?:/i.test(url)) url = applyUrlRules(url, rules, host);
      if (url.startsWith("data:")) {
        if (!/^data:image\//i.test(url) || url.length > MAX_DATA_URL || /^data:image\/svg/i.test(url)) return;
      } else if (url.startsWith("blob:")) {
        // only valid inside this page — download path fetches it in-page
      } else if (!/^https?:/i.test(url) || url.length > MAX_HTTP_URL) {
        return;
      }
      const key = dedupeKey(url) || url.slice(0, 400);
      if (seen.has(key)) return;
      seen.add(key);
      const i = info || {};
      const item = { type, src: url, ext: extOf(url), width: i.width || 0, height: i.height || 0, source: i.source || "dom" };
      if (MANIFEST_RE.test(url)) item.stream = true;
      if (i.posterUrl) item.posterUrl = i.posterUrl;
      if (i.durationSec > 0) item.durationSec = i.durationSec;
      if (i.detailPageUrl) item.detailPageUrl = i.detailPageUrl;
      if (i.fallbackSrc && i.fallbackSrc !== url) item.fallbackSrc = i.fallbackSrc;
      items.push(item);
    }

    function processImg(el) {
      const cands = [];
      const push = (u) => u && typeof u === "string" && cands.push(u);
      const preferred = [];
      const own = bestUrlFromSrcset(el.getAttribute("srcset") || el.getAttribute("data-srcset") || "");
      if (own) preferred.push(own);
      const pic = el.closest && el.closest("picture");
      if (pic) pic.querySelectorAll("source[srcset]").forEach((s) => preferred.push(bestUrlFromSrcset(s.getAttribute("srcset"))));
      push(el.currentSrc);
      preferred.forEach(push);
      push(el.getAttribute("src"));
      LAZY_IMG_ATTRS.forEach((a) => push(el.getAttribute(a)));
      const wrap = el.closest && el.closest("a[href]");
      if (wrap && isLikelyDirectImageUrl(wrap.href)) push(wrap.href.split("#")[0]);
      cands.forEach((c) => /^https?:|^\/|^\./i.test(c) && rawCandidates.push(absUrl(c, pageHref)));

      let best = bestUrlFromCandidates(cands, pageHref, preferred.filter(Boolean));
      if (!best) return;
      best = upgradePixelWidthThumb(best);
      if (!best.startsWith("data:") && isLikelyHtmlPageUrl(best, pageHref) && !isLikelyDirectImageUrl(best)) return;

      // A loaded image that is genuinely tiny (and has no bigger variant) is an icon/spacer;
      // not-yet-loaded lazy images have no natural size yet and are kept.
      const nw = el.naturalWidth || 0;
      const nh = el.naturalHeight || 0;
      const loaded = el.complete && nw > 0;
      const shown = el.currentSrc || absUrl(el.getAttribute("src") || "", pageHref);
      if (loaded && best === shown && (nw < minSize || nh < minSize)) return;

      // best may be a guess (heuristic / _NNNpx rewrite) the page never declared — keep a real URL to fall back to.
      const declared = new Set(cands.map((c) => (c.startsWith("data:") ? c : absUrl(c, pageHref))));
      add("image", best, {
        width: nw,
        height: nh,
        source: best === shown ? "dom" : "upgraded",
        detailPageUrl: findDetailLink(el, loc),
        fallbackSrc: declared.has(best) ? "" : shown || cands.map((c) => absUrl(c, pageHref)).find(Boolean) || "",
      });
    }

    // Generators often paint to <canvas> with no <img>; tainted (cross-origin) canvases throw — skipped.
    function processCanvas(el) {
      if (o.canvas === false) return;
      const w = el.width || 0;
      const h = el.height || 0;
      if (w < Math.max(minSize, 96) || h < Math.max(minSize, 96)) return;
      try {
        // Collected lives in chrome.storage.local (~10MB, no unlimitedStorage) — keep canvas exports small.
        let data = el.toDataURL("image/jpeg", 0.9);
        if (data.length > MAX_CANVAS_DATA_URL) data = el.toDataURL("image/jpeg", 0.7);
        if (data.length > MAX_CANVAS_DATA_URL) return;
        if (data && data.length > 200) add("image", data, { width: w, height: h, source: "canvas" });
      } catch (_) {}
    }

    function processVideo(el) {
      const cands = [];
      const push = (u) => u && String(u).trim() && cands.push(String(u).trim());
      push(el.currentSrc);
      push(el.getAttribute("src"));
      LAZY_VIDEO_ATTRS.forEach((a) => push(el.getAttribute(a)));
      el.querySelectorAll("source").forEach((s) => {
        push(s.getAttribute("src"));
        push(bestUrlFromSrcset(s.getAttribute("srcset") || ""));
      });
      let best = "";
      let bestScore = -999999;
      let blobFallback = "";
      for (const c of cands) {
        const a = c.startsWith("blob:") || c.startsWith("data:") ? c : absUrl(c, pageHref);
        if (!a) continue;
        if (a.startsWith("blob:") || a.startsWith("data:")) {
          blobFallback = blobFallback || a;
          continue;
        }
        if (isLikelyHtmlPageUrl(a, pageHref)) continue;
        const sc = scoreVideoUrl(a);
        if (sc > bestScore) [bestScore, best] = [sc, a];
      }
      best = best || blobFallback;
      if (!best) return;
      const poster = el.getAttribute("poster") ? absUrl(el.getAttribute("poster"), pageHref) : "";
      const fromEl = !MANIFEST_RE.test(best) && (best === el.currentSrc || best === absUrl(el.getAttribute("src") || "", pageHref));
      add("video", best, {
        width: fromEl ? el.videoWidth || 0 : 0,
        height: fromEl ? el.videoHeight || 0 : 0,
        posterUrl: /^https?:/i.test(poster) ? poster : "",
        durationSec: isFinite(el.duration) ? el.duration : 0,
        source: "dom",
      });
    }

    walkElements(doc.documentElement, (el) => {
      const t = el.tagName;
      if (t === "IMG") processImg(el);
      else if (t === "VIDEO") processVideo(el);
      else if (t === "CANVAS") processCanvas(el);
      else if (t === "SOURCE" && el.parentNode && el.parentNode.tagName === "PICTURE" && !el.parentNode.querySelector("img")) {
        const u = bestUrlFromSrcset(el.getAttribute("srcset") || "") || el.getAttribute("src");
        if (u) add("image", absUrl(u, pageHref), { source: "picture" });
      } else if (t !== "IMG" && el.hasAttribute("data-src") && /image|img|photo/i.test(String(el.className || ""))) {
        const u = absUrl(el.getAttribute("data-src"), pageHref);
        if (isLikelyDirectImageUrl(u)) add("image", u, { source: "lazy" });
      }
    });

    // og / twitter meta
    if (doc.head) {
      doc.head
        .querySelectorAll('meta[property="og:image"], meta[property="og:image:url"], meta[name="twitter:image"], meta[name="twitter:image:src"]')
        .forEach((m) => {
          const c = (m.getAttribute("content") || "").trim();
          if (c) add("image", absUrl(c, pageHref), { source: "meta" });
        });
      doc.head
        .querySelectorAll('meta[property="og:video:url"], meta[property="og:video:secure_url"], meta[property="og:video"], meta[name="twitter:player:stream"]')
        .forEach((m) => {
          const c = absUrl((m.getAttribute("content") || "").trim(), pageHref);
          if (c && !isLikelyHtmlPageUrl(c, pageHref)) add("video", c, { source: "meta" });
        });
    }

    // JSON-LD VideoObject contentUrl
    doc.querySelectorAll('script[type="application/ld+json"]').forEach((s) => {
      let data;
      try {
        data = JSON.parse(s.textContent || "");
      } catch (_) {
        return;
      }
      const stack = [data];
      while (stack.length) {
        const n = stack.pop();
        if (!n || typeof n !== "object") continue;
        if (Array.isArray(n)) {
          stack.push(...n);
          continue;
        }
        const types = [].concat(n["@type"] || []).map((x) => String(x).toLowerCase());
        if (types.includes("videoobject")) {
          [].concat(n.contentUrl || []).forEach((u) => {
            const a = absUrl(String(u), pageHref);
            if (/^https?:/i.test(a) && !isLikelyHtmlPageUrl(a, pageHref)) add("video", a, { source: "jsonld" });
          });
        }
        Object.keys(n).forEach((k) => typeof n[k] === "object" && stack.push(n[k]));
      }
    });

    // Resource timing: what DevTools' Network tab saw, incl. media the DOM hides behind blob: players.
    try {
      const entries = (win.performance && win.performance.getEntriesByType && win.performance.getEntriesByType("resource")) || [];
      const vids = [];
      const imgs = [];
      for (const e of entries) {
        const n = (e && e.name) || "";
        if (!/^https?:/i.test(n) || n.length > MAX_HTTP_URL) continue;
        const p = n.split("?")[0].toLowerCase();
        if (/\.(mp4|webm|m4v|mov|mkv|m3u8|mpd)$/.test(p)) vids.push(n);
        else if (/\.(jpe?g|png|gif|webp|avif)$/.test(p) && !/avatar|\/icon|emoji|favicon/.test(n.toLowerCase())) imgs.push(n);
      }
      // A master playlist and its variant/segment playlists all show up — keep the masters first.
      vids.sort((a, b) => scoreVideoUrl(b) - scoreVideoUrl(a));
      vids.slice(0, 28).forEach((u) => !isLikelyHtmlPageUrl(u, pageHref) && add("video", u, { source: "network" }));
      imgs.sort((a, b) => scoreImageUrl(b) - scoreImageUrl(a));
      imgs.slice(0, o.resourceImages == null ? 28 : o.resourceImages).forEach((u) => add("image", u, { source: "network" }));
    } catch (_) {}

    // CSS background-image on gallery-looking containers (bounded: getComputedStyle is not free).
    if (o.background !== false) {
      let checked = 0;
      let added = 0;
      walkElements(doc.documentElement, (el) => {
        if (added >= 40 || checked >= 160) return;
        if (/^(IMG|SCRIPT|STYLE|SVG|VIDEO|CANVAS)$/.test(el.tagName)) return;
        if (!/gallery|photo|image|thumb|media|tile|card|figure|poster|cover|hero|banner|slide/i.test(String(el.className || "") + " " + (el.id || ""))) return;
        checked++;
        let bg = "";
        try {
          bg = win.getComputedStyle(el).backgroundImage || "";
        } catch (_) {}
        const m = /url\(["']?([^"')]+)["']?\)/i.exec(bg);
        if (!m) return;
        const u = absUrl(m[1].trim(), pageHref);
        if (!/^https?:/i.test(u) || !IMAGE_EXT_RE.test(pathOf(u))) return;
        added++;
        rawCandidates.push(u);
        add("image", heuristicUpgrade(u), { source: "background", fallbackSrc: u });
      });
    }

    // Links straight to media files (directory listings, "download original" anchors).
    if (o.links !== false) {
      doc.querySelectorAll("a[href]").forEach((a) => {
        const u = absUrl(a.getAttribute("href"), pageHref);
        if (!/^https?:/i.test(u)) return;
        const p = pathOf(u);
        if (VIDEO_EXT_RE.test(p)) add("video", u, { source: "link" });
        else if (isLikelyDirectImageUrl(u)) add("image", u, { source: "link" });
      });
    }

    const existing = new Set(rules.filter((r) => hostMatchesRule(host, r.domain)).map((r) => r.replaceFrom));
    return {
      pageUrl: pageHref,
      pageTitle: doc.title || "",
      items,
      suggestions: suggestUrlRules(rawCandidates).filter((s) => !existing.has(s.replaceFrom)),
    };
  }

  /** Merge per-frame scan results (executeScript allFrames) into one, top frame first, deduped by identity key. */
  function mergeFrameScans(results) {
    const out = { pageUrl: "", pageTitle: "", items: [], suggestions: [] };
    const seen = new Set();
    const seenSug = new Set();
    for (const r of results || []) {
      if (!r) continue;
      out.pageUrl = out.pageUrl || r.pageUrl || "";
      out.pageTitle = out.pageTitle || r.pageTitle || "";
      for (const it of r.items || []) {
        if (!it || !it.src) continue;
        const key = dedupeKey(it.src) || it.src;
        if (seen.has(key)) continue;
        seen.add(key);
        out.items.push(it);
      }
      for (const s of r.suggestions || []) {
        if (seenSug.has(s.replaceFrom)) continue;
        seenSug.add(s.replaceFrom);
        out.suggestions.push(s);
      }
    }
    return out;
  }

  g.pcHubMediaScan = {
    scanDocument,
    mergeFrameScans,
    parseDetailPageMedia,
    bestUrlFromSrcset,
    bestUrlFromCandidates,
    scoreImageUrl,
    scoreVideoUrl,
    heuristicUpgrade,
    upgradePixelWidthThumb,
    isLikelyDirectImageUrl,
    isLikelyHtmlPageUrl,
    applyUrlRules,
    suggestUrlRules,
    hostMatchesRule,
    dedupeKey,
    itemCategory,
  };
})(typeof window !== "undefined" ? window : globalThis);
