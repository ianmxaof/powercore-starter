// Vincent browser agent (side-panel). NL → bounded page tools → markdown / zip.
// Works with any LLM for chat; scrape/zip jobs run locally so a weak model still delivers.

(function (global) {
  const MAX_PAGES_DEFAULT = 4;
  const MAX_PAGES_HARD = 8;
  const MAX_LINKS = 500;
  const MAX_MEDIA = 200;
  const PAGE_WAIT_MS = 1800;

  function sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
  }

  // ---- Routing policy: chat by default; a browser job (scrape / zip / export on the active tab) runs
  // immediately ONLY on an explicit signal: a slash command or a "browser" suggestion chip (the caller
  // knows which). A natural-language sentence that merely looks like a job is only ever *suggested*
  // ("Run on this tab" under the reply) and never auto-runs.
  const SLASH_JOBS = {
    scrape: "scrape links",
    download: "download images and videos zip",
    export: "export links as markdown",
    zip: "zip images",
  };

  // "/download images" -> { command: "download", jobText: "download images" }; "/scrape" alone gets a
  // sensible default job. Anything else (including unknown /commands) is not a slash job.
  function parseSlashJob(text) {
    const m = /^\/(scrape|download|export|zip)(?:\s+([\s\S]*))?$/i.exec(String(text || "").trim());
    if (!m) return null;
    const command = m[1].toLowerCase();
    const rest = (m[2] || "").trim();
    return { command, jobText: rest ? command + " " + rest : SLASH_JOBS[command] };
  }

  const JOB_POLITE = /^(?:please\s+)?(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?/i;
  const JOB_QUESTION = /^(how|what|what's|whats|why|which|when|where|who|is|are|do|does|did|should|can|could|would|will)\b/;
  const JOB_CODE = /\b(write|code|script|python|javascript|typescript|node|function|regex|snippet|program|programming|api|library|bash|powershell|sql|pandas|selenium|puppeteer|beautifulsoup|curl)\b/;
  const JOB_THINK = /\b(summari[sz]e|summary|explain|tl;?dr|pros and cons|pros\/cons|key points|analy[sz]e|review|describe|translate|rewrite|compare|opinion)\b/;
  const JOB_VERB = /^(scrape|collect|gather|extract|harvest|pull|grab|download|zip|export|list|save|get|fetch)\b/;
  const JOB_TARGET = /\b(this|current|open|that)\s+(page|tab|site|website|webpage)\b|\bon (the )?(page|tab)\b|\bpages?\s*\d+/;

  // "suggest" = an imperative verb + an explicit page/tab target ("scrape this page"): chat as usual,
  // but offer the one-click "Run on this tab". "chat" = everything else. Never means "run", so the
  // chip costs one click when it's a false positive.
  // Questions, code requests and summarise/explain/pros-and-cons asks are never jobs.
  function jobIntent(text) {
    const raw = String(text || "").trim();
    if (!raw || raw.startsWith("/")) return "chat";
    const body = raw.replace(JOB_POLITE, "");
    const polite = body.length !== raw.length;
    const t = body.toLowerCase();
    if (JOB_QUESTION.test(t)) return "chat";
    if (!polite && /\?\s*$/.test(t)) return "chat";
    if (JOB_CODE.test(t) || JOB_THINK.test(t)) return "chat";
    if (!JOB_VERB.test(t)) return "chat";
    return JOB_TARGET.test(t) ? "suggest" : "chat";
  }

  function parseJob(text) {
    const t = String(text || "").toLowerCase();
    const wantsZip = /\bzip\b/.test(t) || /\bdownload (them|all|these)\b/.test(t);
    const wantsMedia =
      /\b(webm|mp4|gif|png|jpe?g|webp|images?|videos?|media)\b/.test(t) &&
      !(/\blinks?\b/.test(t) && !/\b(image|video|webm|mp4|gif|png|media)\b/.test(t));
    // Prefer media job when format + zip; prefer links when "links/offers" present.
    const wantsLinks =
      /\b(links?|urls?|hrefs?|offers?)\b/.test(t) || (!wantsMedia && /\bscrape\b/.test(t));

    let mediaFilter = null;
    if (/\bwebm\b/.test(t)) mediaFilter = ["webm"];
    else if (/\bmp4\b/.test(t)) mediaFilter = ["mp4"];
    else if (/\bgif\b/.test(t)) mediaFilter = ["gif"];
    else if (/\bpng\b/.test(t)) mediaFilter = ["png"];
    else if (/\bjpe?g\b/.test(t)) mediaFilter = ["jpg", "jpeg"];
    else if (/\bwebp\b/.test(t)) mediaFilter = ["webp"];
    else if (/\bvideos?\b/.test(t)) mediaFilter = ["webm", "mp4", "mkv", "mov"];
    else if (/\bimages?\b/.test(t) || /\bmedia\b/.test(t)) mediaFilter = ["png", "jpg", "jpeg", "gif", "webp", "webm", "mp4"];

    let maxPages = MAX_PAGES_DEFAULT;
    const range = t.match(/\bpages?\s*(\d+)\s*[-–to]+\s*(\d+)\b/);
    const nPages = t.match(/\b(?:first\s+)?(\d+)\s+pages?\b/) || t.match(/\ball\s+(\d+)\s+pages?\b/);
    if (range) {
      const a = Number(range[1]);
      const b = Number(range[2]);
      maxPages = Math.min(MAX_PAGES_HARD, Math.max(1, b - a + 1));
    } else if (nPages) {
      maxPages = Math.min(MAX_PAGES_HARD, Math.max(1, Number(nPages[1])));
    } else if (/\ball pages\b|\bevery page\b/.test(t)) {
      maxPages = MAX_PAGES_HARD;
    } else if (/\bthis page\b|\bcurrent page\b|\bone page\b/.test(t)) {
      maxPages = 1;
    }

    const offerBias = /\b(offer|affiliate|outbound|external)\b/.test(t);
    // "/scrape only github links" — keep github.com hrefs OR labels that mention github
    // (X/t.co wrappers often hide the real host in the href).
    const hostFilter = /\bgithub\b/.test(t) ? "github" : null;

    let mode = "links";
    if (wantsMedia && (wantsZip || mediaFilter)) mode = "media";
    else if (wantsLinks) mode = "links";
    else if (wantsMedia) mode = "media";

    return {
      mode,
      wantsZip: wantsZip || mode === "media",
      mediaFilter,
      maxPages,
      offerBias,
      hostFilter,
      asMarkdown: /\bmarkdown\b|\b\.md\b|\bas (a )?list\b|\bclean list\b/.test(t) || mode === "links",
    };
  }

  function tabIsInjectable(url) {
    return !!url && !/^(chrome|chrome-extension|edge|about|devtools):/i.test(url);
  }

  async function activeTab() {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || tab.id == null) throw new Error("No active tab.");
    if (!tabIsInjectable(tab.url || "")) {
      throw new Error("This page blocks extensions (chrome://, Web Store, etc.). Open a normal http(s) page.");
    }
    return tab;
  }

  async function ensureTools(tabId) {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["media-scan-lib.js", "page-tools.js"] });
  }

  async function callInTab(tabId, fnName, args) {
    await ensureTools(tabId);
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId },
      func: (name, a) => {
        const fn = window[name];
        if (typeof fn !== "function") return { __error: "missing_" + name };
        return fn(a);
      },
      args: [fnName, args == null ? null : args],
    });
    if (result && result.__error) throw new Error("Page tools not ready: " + result.__error);
    return result;
  }

  // Cheap, counts-only page read for empty-state chip ranking — no markdown
  // body, no zip, capped well below the real scrape jobs' limits. Never
  // throws: callers get { ok: false } on chrome:// pages, inject failures,
  // or any other page that blocks content scripts.
  async function getTabSignals(tabId) {
    try {
      const extract = await callInTab(tabId, "pcHubExtractPage", {
        links: true,
        media: true,
        text: false,
        maxLinks: 150,
        maxMedia: 150,
      });
      let pagination = null;
      try {
        pagination = await callInTab(tabId, "pcHubFindPagination", null);
      } catch (_) {
        pagination = null;
      }
      const links = (extract && extract.links) || [];
      const media = (extract && extract.media) || [];
      const pageUrl = (extract && extract.pageUrl) || "";
      let host = "";
      try {
        host = new URL(pageUrl).hostname;
      } catch (_) {
        host = "";
      }
      return {
        ok: true,
        pageUrl,
        pageTitle: (extract && extract.pageTitle) || "",
        host,
        linkCount: links.length,
        offerLinkCount: links.filter((l) => l.offerish).length,
        externalLinkCount: links.filter((l) => l.external).length,
        imageCount: media.filter((m) => m.type === "image").length,
        videoCount: media.filter((m) => m.type === "video").length,
        hasNextPage: !!(pagination && pagination.hasNext),
      };
    } catch (e) {
      return { ok: false, reason: (e && e.message) || "inject_failed" };
    }
  }

  async function waitForSettle(tabId, prevUrl) {
    const start = Date.now();
    while (Date.now() - start < 10000) {
      await sleep(PAGE_WAIT_MS);
      try {
        const tab = await chrome.tabs.get(tabId);
        if (tab.status === "complete" && tab.url && tab.url !== prevUrl) return tab.url;
        if (tab.status === "complete") return tab.url || prevUrl;
      } catch (_) {
        return prevUrl;
      }
    }
    try {
      const tab = await chrome.tabs.get(tabId);
      return tab.url || prevUrl;
    } catch (_) {
      return prevUrl;
    }
  }

  function linkMatchesHostFilter(link, hostFilter) {
    if (!hostFilter) return true;
    const href = String((link && link.href) || "");
    const text = String((link && link.text) || "");
    if (hostFilter === "github") {
      if (/github\.com/i.test(href) || /github\.com/i.test(text)) return true;
      // Truncated labels like "http:// github…fire crawl …" still count.
      if (/\bgithub\b/i.test(text) && !/^https?:\/\/x\.com\b/i.test(href)) return true;
      return false;
    }
    try {
      const host = new URL(href).hostname.replace(/^www\./i, "").toLowerCase();
      return host === hostFilter || host.endsWith("." + hostFilter);
    } catch (_) {
      return false;
    }
  }

  function filterLinks(links, offerBias, hostFilter) {
    let list = Array.isArray(links) ? links.slice() : [];
    if (hostFilter) {
      list = list.filter((l) => linkMatchesHostFilter(l, hostFilter));
    }
    if (offerBias) {
      const preferred = list.filter((l) => l.external || l.offerish);
      if (preferred.length >= 3) list = preferred;
    }
    list = list.filter((l) => l.href && !/#$/.test(l.href));
    const seen = new Set();
    const out = [];
    for (const l of list) {
      if (seen.has(l.href)) continue;
      seen.add(l.href);
      out.push(l);
      if (out.length >= MAX_LINKS) break;
    }
    return out;
  }

  function filterMedia(items, mediaFilter) {
    let list = Array.isArray(items) ? items.slice() : [];
    list = list.filter((m) => m && m.src && !String(m.src).startsWith("data:"));
    if (mediaFilter && mediaFilter.length) {
      const set = new Set(mediaFilter.map((x) => x.toLowerCase()));
      list = list.filter((m) => {
        const ext = String(m.ext || "").toLowerCase();
        if (ext && set.has(ext)) return true;
        const src = String(m.src).toLowerCase();
        return mediaFilter.some((f) => src.includes("." + f));
      });
    }
    const seen = new Set();
    const out = [];
    for (const m of list) {
      if (seen.has(m.src)) continue;
      seen.add(m.src);
      out.push(m);
      if (out.length >= MAX_MEDIA) break;
    }
    return out;
  }

  function linksToMarkdown(links, meta) {
    const lines = [];
    lines.push(`# Page links`);
    lines.push("");
    lines.push(`Source: ${meta.pageTitle || "(untitled)"}`);
    lines.push(`Start URL: ${meta.startUrl}`);
    if (meta.pagesVisited > 1) lines.push(`Pages scanned: ${meta.pagesVisited}`);
    lines.push(`Count: ${links.length}`);
    lines.push("");
    links.forEach((l, i) => {
      const label = (l.text && l.text.trim()) || l.href;
      lines.push(`${i + 1}. [${label.replace(/[\[\]]/g, "")}](${l.href})`);
    });
    lines.push("");
    return lines.join("\n");
  }

  function mediaToMarkdown(items, meta) {
    const lines = [];
    lines.push(`# Page media`);
    lines.push("");
    lines.push(`Source: ${meta.pageTitle || "(untitled)"}`);
    lines.push(`URL: ${meta.startUrl}`);
    lines.push(`Count: ${items.length}`);
    if (meta.zipName) lines.push(`ZIP: ${meta.zipName}`);
    lines.push("");
    items.forEach((m, i) => {
      lines.push(`${i + 1}. \`${m.ext || m.type || "file"}\` ${m.src}`);
    });
    lines.push("");
    return lines.join("\n");
  }

  async function collectAcrossPages(tab, job, onStatus) {
    const allLinks = [];
    const seen = new Set();
    let pageTitle = "";
    const startUrl = tab.url;
    let pages = 0;

    for (let i = 0; i < job.maxPages; i++) {
      onStatus && onStatus(`Scanning page ${i + 1}/${job.maxPages}…`);
      const snap = await callInTab(tab.id, "pcHubExtractPage", { links: true, media: false, text: false });
      if (!pageTitle) pageTitle = snap.pageTitle || "";
      pages += 1;
      for (const l of filterLinks(snap.links || [], job.offerBias, job.hostFilter)) {
        if (seen.has(l.href)) continue;
        seen.add(l.href);
        allLinks.push(l);
      }

      if (i + 1 >= job.maxPages) break;
      const before = (await chrome.tabs.get(tab.id)).url;
      onStatus && onStatus(`Opening next page (${i + 2})…`);
      const clicked = await callInTab(tab.id, "pcHubClickPaginationNext", null);
      if (!clicked || !clicked.ok) break;
      await waitForSettle(tab.id, before);
    }

    return {
      links: allLinks,
      meta: { pageTitle, startUrl, pagesVisited: pages },
    };
  }

  async function collectMedia(tab, job, onStatus) {
    onStatus && onStatus("Scanning media on this page…");
    // Light scroll to encourage lazy loads
    try {
      await callInTab(tab.id, "pcHubScrollPage", null);
      await sleep(800);
      await callInTab(tab.id, "pcHubScrollPage", null);
      await sleep(600);
    } catch (_) {}

    const snap = await callInTab(tab.id, "pcHubExtractPage", { links: false, media: true, text: false });
    const items = filterMedia(snap.media || [], job.mediaFilter);
    return {
      items,
      meta: { pageTitle: snap.pageTitle, startUrl: snap.pageUrl || tab.url },
    };
  }

  async function downloadMarkdown(md, basename) {
    const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const settings =
      typeof pcHubGetSettings === "function"
        ? await pcHubGetSettings()
        : { downloadFolder: "PowerCore Hub", useSaveAsPrompt: false };
    const stamp =
      typeof pcHubDateStamp === "function"
        ? pcHubDateStamp()
        : new Date().toISOString().slice(0, 10);
    const file = `${basename || "vincent-links"}-${stamp}.md`;
    const filename =
      typeof pcHubRoutedPath === "function"
        ? pcHubRoutedPath(file, settings.downloadFolder)
        : `PowerCore Hub/${file}`;
    try {
      const downloadId = await chrome.downloads.download({
        url,
        filename,
        saveAs: !!settings.useSaveAsPrompt,
        conflictAction: "uniquify",
      });
      if (typeof pcHubRevokeWhenDone === "function") pcHubRevokeWhenDone(downloadId, url);
      else setTimeout(() => URL.revokeObjectURL(url), 60000);
      return filename;
    } catch (e) {
      URL.revokeObjectURL(url);
      throw e;
    }
  }

  async function zipMedia(items, onStatus) {
    if (typeof pcHubFetchBlob !== "function" || typeof pcHubBuildZip !== "function") {
      throw new Error("ZIP helpers missing — reload the Hub extension.");
    }
    const settings = await pcHubGetSettings();
    const folder = settings.downloadFolder || "PowerCore Hub";
    const entries = [];
    const usedNames = new Set();
    let failed = 0;
    for (let i = 0; i < items.length; i++) {
      const item = items[i];
      onStatus && onStatus(`Fetching ${i + 1}/${items.length}…`);
      try {
        const blob = await pcHubFetchBlob(item.src);
        let name =
          typeof pcHubFilenameFromUrl === "function"
            ? pcHubFilenameFromUrl(item.src, i)
            : `item-${i + 1}`;
        let ext = item.ext || "";
        if (!ext) {
          const path = String(item.src).split("?")[0];
          const m = path.match(/\.([a-z0-9]{2,5})$/i);
          ext = m ? m[1].toLowerCase() : item.type === "video" ? "webm" : "bin";
        }
        if (!/\.[a-z0-9]+$/i.test(name)) name = `${name}.${ext}`;
        while (usedNames.has(name)) name = `dup-${i}-${name}`;
        usedNames.add(name);
        const data =
          typeof pcHubBlobBytes === "function"
            ? await pcHubBlobBytes(blob)
            : new Uint8Array(await blob.arrayBuffer());
        entries.push({ name, data });
      } catch (_) {
        failed += 1;
      }
    }
    if (!entries.length) throw new Error("Could not fetch any media files (hotlink block or empty set).");
    onStatus && onStatus("Building ZIP…");
    const zipBlob = pcHubBuildZip(entries);
    const zipUrl = URL.createObjectURL(zipBlob);
    const stamp =
      typeof pcHubDateStamp === "function"
        ? pcHubDateStamp()
        : new Date().toISOString().slice(0, 10);
    const zipFile = `vincent-media-${stamp}.zip`;
    const filename =
      typeof pcHubRoutedPath === "function"
        ? pcHubRoutedPath(zipFile, folder)
        : `${folder}/${zipFile}`;
    try {
      const downloadId = await chrome.downloads.download({
        url: zipUrl,
        filename,
        saveAs: !!settings.useSaveAsPrompt,
        conflictAction: "uniquify",
      });
      if (typeof pcHubRevokeWhenDone === "function") pcHubRevokeWhenDone(downloadId, zipUrl);
      else setTimeout(() => URL.revokeObjectURL(zipUrl), 60000);
      return { zipName: filename, count: entries.length, failed };
    } catch (e) {
      URL.revokeObjectURL(zipUrl);
      throw e;
    }
  }

  /**
   * @returns {Promise<{ok:boolean, content?:string, extras?:string[], error?:string, artifact?:string}>}
   */
  async function runBrowserJob(text, opts) {
    const onStatus = (opts && opts.onStatus) || function () {};
    try {
      const job = parseJob(text);
      const tab = await activeTab();
      await ensureTools(tab.id);

      if (job.mode === "media") {
        const { items, meta } = await collectMedia(tab, job, onStatus);
        if (!items.length) {
          return {
            ok: true,
            content:
              "No matching media on this page" +
              (job.mediaFilter ? ` (filter: ${job.mediaFilter.join(", ")})` : "") +
              ". Try scrolling the page first, or open a results grid.",
          };
        }
        let zipMeta = null;
        if (job.wantsZip) {
          zipMeta = await zipMedia(items, onStatus);
          meta.zipName = zipMeta.zipName;
        }
        const md = mediaToMarkdown(items, meta);
        let artifact = null;
        if (job.asMarkdown || !job.wantsZip) {
          onStatus && onStatus("Saving markdown…");
          artifact = await downloadMarkdown(md, "vincent-media");
        }
        const extras = [];
        if (zipMeta) extras.push(`ZIP: ${zipMeta.zipName} (${zipMeta.count} file(s)${zipMeta.failed ? `, ${zipMeta.failed} failed` : ""})`);
        if (artifact) extras.push(`Markdown: ${artifact}`);
        return {
          ok: true,
          content: md.slice(0, 12000) + (md.length > 12000 ? "\n\n…(truncated in chat; full list in the download)\n" : ""),
          extras,
          artifact: zipMeta ? zipMeta.zipName : artifact,
        };
      }

      // links mode (default for scrape jobs)
      const { links, meta } = await collectAcrossPages(tab, job, onStatus);
      if (!links.length) {
        return {
          ok: true,
          content: "No links found across the scanned pages. Try a different page, or ask for media instead.",
        };
      }
      const md = linksToMarkdown(links, meta);
      onStatus && onStatus("Saving markdown…");
      const artifact = await downloadMarkdown(md, "vincent-links");
      return {
        ok: true,
        content: md.slice(0, 12000) + (md.length > 12000 ? "\n\n…(truncated in chat; full list downloaded)\n" : ""),
        extras: [`Saved: ${artifact}`, `Links: ${links.length}`, `Pages: ${meta.pagesVisited}`],
        artifact,
      };
    } catch (e) {
      return { ok: false, error: (e && e.message) || String(e) };
    }
  }

  // Hub is "me + this tab". Default: attach page text. Skip only clear off-tab asks
  // (greetings, pure math, code-without-page, error-message without page deixis).
  // Do not try to NLU-gate every English paraphrase — the answering model needs the body.
  const PAGE_NOUN =
    "page|tab|site|website|webpage|article|post|thread|document|doc|reddit|discussion|question|story|content|comments?";

  function parseGoogleDocId(url) {
    const m = String(url || "").match(/docs\.google\.com\/document\/d\/([a-zA-Z0-9_-]+)/i);
    return m ? m[1] : null;
  }

  /** Google Docs puts the body in a canvas / closed DOM — innerText is mostly chrome. */
  function looksLikeDocsChromeShell(text) {
    const t = String(text || "");
    if (!t.trim()) return false;
    const hits = [
      /Request edit access/i,
      /Turn on screen reader support/i,
      /Headings you add to the document will appear here/i,
      /Document tabs/i,
      /Ask Gemini/i,
      /To enable screen reader support/i,
      /Make this doc more/i,
    ].filter((re) => re.test(t)).length;
    if (hits >= 2) return true;
    if (hits >= 1 && t.length < 900) return true;
    return false;
  }

  async function fetchGoogleDocPlainText(url) {
    const id = parseGoogleDocId(url);
    if (!id) return { ok: false, text: "", reason: "not_gdoc" };
    const exportUrl = `https://docs.google.com/document/d/${id}/export?format=txt`;
    try {
      const res = await fetch(exportUrl, { credentials: "include", redirect: "follow" });
      if (!res.ok) return { ok: false, text: "", reason: "http_" + res.status, status: res.status };
      let text = await res.text();
      const head = text.slice(0, 400);
      if (/<!DOCTYPE html/i.test(head) || /accounts\.google\.com/i.test(head) || /Sign in/i.test(head)) {
        return { ok: false, text: "", reason: "auth_wall" };
      }
      text = String(text || "").trim();
      if (!text || looksLikeDocsChromeShell(text)) {
        return { ok: false, text: "", reason: "empty_or_shell" };
      }
      return { ok: true, text: text.slice(0, 50000), source: "gdocs_export_txt", docId: id };
    } catch (e) {
      return { ok: false, text: "", reason: (e && e.message) || "fetch_failed" };
    }
  }

  function skipsPageContext(text) {
    const t = String(text || "").trim().toLowerCase();
    if (!t) return true;
    if (/^(say\s+)?(hi|hello|hey|thanks|thank you|ok|okay|yo|sup)[.!?\s]*$/i.test(t)) return true;
    if (/^(what('s| is)|whats)\s+\d/.test(t) && t.length < 48) return true;
    // Coding / how-to without page deixis — don't dump the open Reddit tab into the prompt.
    if (JOB_CODE.test(t) && !/\b(this|page|tab|site|document|here)\b/.test(t)) return true;
    if (/\berror message\b/.test(t) && !new RegExp(`\\b(${PAGE_NOUN})\\b`).test(t)) return true;
    return false;
  }

  function wantsPageContext(text) {
    return !skipsPageContext(text);
  }

  /** Strong page deixis — host gate for empty extract (stricter than wantsPageContext). */
  function pageDeixis(text) {
    const t = String(text || "").toLowerCase();
    if (!t) return false;
    if (/\b(this|current|open|active)\s+(tab|page|site|document|article)\b/.test(t)) return true;
    if (/\b(see|read|look at|view)\s+(this\s+)?(tab|page)\b/.test(t)) return true;
    if (/\bon\s+(this|the)\s+(tab|page)\b/.test(t)) return true;
    if (/\b(tab|page)\s+(you\s+see|here)\b/.test(t)) return true;
    if (/\bcan you see this\b/.test(t)) return true;
    return false;
  }

  /** User override: allow answering from URL/title without page body. */
  function allowsPageBlindProceed(text) {
    const t = String(text || "").toLowerCase();
    if (!t) return false;
    if (/\bwithout\s+(page|tab)(\s+text)?\b/.test(t)) return true;
    if (/\b(proceed|continue|anyway)\b.{0,48}\bwithout\b/.test(t)) return true;
    if (/\b(url|title)\s+only\b/.test(t)) return true;
    if (/\bdon'?t\s+(need|read|bother)\s+(the\s+)?(page|tab)\b/.test(t)) return true;
    return false;
  }

  /**
   * Empty extract → host recovery (do not invent deliverable from URL/title).
   * Single-tab: requires page deixis. Multi-tab: zero successful bodies is enough.
   */
  function pageBlindRecoveryNeeded(ctx, text) {
    if (!ctx || ctx.ok === false) return false;
    if (!ctx.withTextRequested) return false;
    if (allowsPageBlindProceed(text)) return false;
    const multi = ctx.focusMode === "all" || ctx.focusMode === "tabs";
    if (multi) {
      if (typeof ctx.bodiesOk === "number") return ctx.bodiesOk === 0;
      const raw = String(ctx.text || "").trim();
      if (!raw) return true;
      // Placeholder-only packs (### title + no page text) still count as blind.
      const chunks = raw.split(/\n(?=### )/);
      const hasRealBody = chunks.some((block) => {
        const body = String(block).replace(/^### [^\n]*\n?/, "").trim();
        return body && body !== "(no page text)" && !/^\(body omitted/.test(body);
      });
      return !hasRealBody;
    }
    if (!pageDeixis(text)) return false;
    if (ctx.text && String(ctx.text).trim()) return false;
    return true;
  }

  function pageBlindRecoveryChips(ctx) {
    return [
      {
        id: "page-blind-scrape",
        skill: "hub-scrape",
        label: "Scrape this tab",
        fill: "/scrape",
        tip: "List this page's links via /scrape",
        policy: "propose_invoke",
      },
    ];
  }

  function pageBlindRecoveryMessage(ctx) {
    if (ctx && (ctx.focusMode === "all" || ctx.focusMode === "tabs")) {
      const sum = ctx.coverageSummary || "0 bodies";
      return `No page text from any attached tab (${sum}). Run /scrape on a readable tab, then ask again — or say proceed without page text.`;
    }
    if (ctx && ctx.injectable === false) {
      return "I can't read this tab (browser internal page). Switch to a normal web page, then ask again — or say proceed without page text.";
    }
    return "I can't read this tab's text. Run /scrape, then ask again — or say proceed without page text.";
  }

  const MULTI_TAB_BUDGET = 24000;
  const MULTI_TAB_FLOOR = 1200;
  const MULTI_TAB_CEIL = 6000;

  /**
   * Pack multi-tab capture into ledger + fair-share bodies.
   * entries: [{ title, url, active?, primary?, injectable?, one? }]
   */
  function packMultiTabCapture(entries, opts) {
    const withText = !!(opts && opts.withText);
    const budget = Math.max(4000, Number((opts && opts.budget) || MULTI_TAB_BUDGET) || MULTI_TAB_BUDGET);
    const focusMode = (opts && opts.focusMode) || "all";
    const ledger = [];
    for (const ent of entries || []) {
      const title = scrubText((ent && ent.title) || "(untitled)");
      const url = (ent && ent.url) || "";
      const row = {
        title,
        url,
        active: !!(ent && ent.active),
        primary: !!(ent && ent.primary),
      };
      if (ent && ent.injectable === false) {
        ledger.push({ ...row, status: "not_injectable" });
        continue;
      }
      if (!withText) {
        ledger.push({ ...row, status: "meta_only" });
        continue;
      }
      const one = (ent && ent.one) || {};
      const raw = String(one.text || "").trim();
      if (!raw) {
        const reason = one.reason ? `error:${String(one.reason).replace(/\s+/g, "_").slice(0, 48)}` : "empty";
        ledger.push({ ...row, status: reason.startsWith("error:") ? reason : "empty" });
        continue;
      }
      ledger.push({ ...row, status: "ok", rawText: raw });
    }

    const okRows = ledger.filter((r) => r.status === "ok" && r.rawText);
    const shareN = Math.max(1, okRows.length || 1);
    const perTab = Math.max(MULTI_TAB_FLOOR, Math.min(MULTI_TAB_CEIL, Math.floor(budget / shareN)));
    const textParts = [];
    let used = 0;
    let bodiesOk = 0;
    let bodiesOmitted = 0;

    for (const row of ledger) {
      if (row.status === "not_injectable" || row.status === "meta_only") continue;
      if (row.status !== "ok") {
        textParts.push(`### ${row.title}\n(no page text)`);
        continue;
      }
      const room = budget - used;
      if (room < 200) {
        row.status = "omitted_budget";
        delete row.rawText;
        textParts.push(`### ${row.title}\n(body omitted — context full)`);
        bodiesOmitted += 1;
        continue;
      }
      const slice = String(row.rawText).slice(0, Math.min(perTab, room));
      textParts.push(`### ${row.title}\n${slice}`);
      used += slice.length;
      bodiesOk += 1;
      delete row.rawText;
    }

    const bodiesEmpty = ledger.filter(
      (r) => r.status === "empty" || String(r.status).startsWith("error:")
    ).length;
    const notInj = ledger.filter((r) => r.status === "not_injectable").length;
    const coverageSummary = withText
      ? `Read ${bodiesOk}/${ledger.length} tabs (${bodiesEmpty} empty, ${bodiesOmitted} omitted, ${notInj} not injectable)`
      : `Listed ${ledger.length} tabs (titles/URLs only — page text not requested)`;
    const coverageLedger = ledger
      .map((r) => {
        const tag = r.active ? " ← active" : r.primary ? " ← primary" : "";
        return `- [${r.status}] ${r.title} | ${r.url}${tag}`;
      })
      .join("\n");
    const allTabsList = ledger
      .map((r) => {
        const tag = r.active ? " ← active" : r.primary ? " ← primary" : "";
        return `- ${r.title} | ${r.url}${tag}`;
      })
      .join("\n");

    return {
      coverageLedger,
      coverageSummary,
      coverage: ledger.map((r) => ({
        title: r.title,
        url: r.url,
        status: r.status,
        active: !!r.active,
        primary: !!r.primary,
      })),
      bodiesOk,
      allTabsList,
      text: textParts.join("\n\n"),
      focusMode,
    };
  }

  async function captureTextFromTab(tab, withText) {
    const pageUrl = (tab && tab.url) || "";
    const pageTitle = (tab && tab.title) || "";
    if (!tabIsInjectable(pageUrl)) {
      return { ok: true, injectable: false, pageUrl, pageTitle, text: "" };
    }
    if (!withText || !tab || tab.id == null) {
      return { ok: true, injectable: true, pageUrl, pageTitle, text: "" };
    }
    if (parseGoogleDocId(pageUrl)) {
      const gdoc = await fetchGoogleDocPlainText(pageUrl);
      if (gdoc && gdoc.ok && gdoc.text) {
        return {
          ok: true,
          injectable: true,
          pageUrl,
          pageTitle,
          text: gdoc.text,
          textSource: gdoc.source,
        };
      }
      return {
        ok: true,
        injectable: true,
        pageUrl,
        pageTitle,
        text: "",
        reason: (gdoc && gdoc.reason) || "gdoc_export_failed",
        gdocHint:
          "Google Docs body is not in the page DOM. Hub tried File→Download as text export and failed (private doc or empty). Paste the body, or File → Download → Plain text.",
      };
    }
    try {
      const extract = await callInTab(tab.id, "pcHubExtractPage", {
        links: false,
        media: false,
        text: true,
      });
      let text = (extract && extract.text) || "";
      if (looksLikeDocsChromeShell(text)) text = "";
      return {
        ok: true,
        injectable: true,
        pageUrl: (extract && extract.pageUrl) || pageUrl,
        pageTitle: (extract && extract.pageTitle) || pageTitle,
        text,
      };
    } catch (e) {
      return {
        ok: true,
        injectable: true,
        pageUrl,
        pageTitle,
        text: "",
        reason: (e && e.message) || "text_failed",
      };
    }
  }

  async function captureActivePageContext(opts) {
    const withText = !!(opts && opts.withText);
    try {
      if (typeof chrome === "undefined" || !chrome.tabs || typeof chrome.tabs.query !== "function") {
        return { ok: false, reason: "no_tabs_api" };
      }
      const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
      if (!tab) return { ok: false, reason: "no_tab" };
      return captureTextFromTab(tab, withText);
    } catch (e) {
      return { ok: false, reason: (e && e.message) || "capture_failed" };
    }
  }

  /** Current-window tabs: ledger for every tab + fair-share bodies when text requested. */
  async function captureAllTabsContext(opts) {
    const withText = !!(opts && opts.withText);
    try {
      if (typeof chrome === "undefined" || !chrome.tabs || typeof chrome.tabs.query !== "function") {
        return { ok: false, reason: "no_tabs_api" };
      }
      const tabs = await chrome.tabs.query({ currentWindow: true });
      if (!tabs || !tabs.length) return { ok: false, reason: "no_tab" };
      const entries = [];
      for (const tab of tabs) {
        const url = (tab && tab.url) || "";
        const title = (tab && tab.title) || "";
        if (!tabIsInjectable(url)) {
          entries.push({
            title,
            url,
            active: !!(tab && tab.active),
            injectable: false,
          });
          continue;
        }
        const one = await captureTextFromTab(tab, withText);
        entries.push({
          title: title || one.pageTitle || "(untitled)",
          url: url || one.pageUrl || "",
          active: !!(tab && tab.active),
          injectable: true,
          one,
        });
      }
      const pack = packMultiTabCapture(entries, {
        withText,
        budget: MULTI_TAB_BUDGET,
        focusMode: "all",
      });
      const activeEnt =
        entries.find((e) => e.active) || entries.find((e) => e.injectable !== false) || entries[0];
      const base = (activeEnt && activeEnt.one) || {
        pageUrl: (activeEnt && activeEnt.url) || "",
        pageTitle: (activeEnt && activeEnt.title) || "",
        injectable: activeEnt ? activeEnt.injectable !== false : true,
      };
      return {
        ...base,
        ok: true,
        ...pack,
      };
    } catch (e) {
      return { ok: false, reason: (e && e.message) || "capture_failed" };
    }
  }

  /** Specific Chrome tab ids: same ledger discipline as all-tabs. */
  async function captureTabsByIds(tabIds, opts) {
    const withText = !!(opts && opts.withText);
    const ids = (Array.isArray(tabIds) ? tabIds : [])
      .map((id) => Number(id))
      .filter((id) => Number.isFinite(id));
    if (!ids.length) return { ok: false, reason: "no_tab" };
    try {
      if (typeof chrome === "undefined" || !chrome.tabs || typeof chrome.tabs.get !== "function") {
        return { ok: false, reason: "no_tabs_api" };
      }
      const entries = [];
      for (let i = 0; i < ids.length; i++) {
        let tab;
        try {
          tab = await chrome.tabs.get(ids[i]);
        } catch (_) {
          continue;
        }
        if (!tab) continue;
        const url = tab.url || "";
        const title = tab.title || "";
        if (!tabIsInjectable(url)) {
          entries.push({
            title,
            url,
            primary: i === 0,
            injectable: false,
          });
          continue;
        }
        const one = await captureTextFromTab(tab, withText);
        entries.push({
          title: title || one.pageTitle || "(untitled)",
          url: url || one.pageUrl || "",
          primary: i === 0,
          injectable: true,
          one,
        });
      }
      if (!entries.length) return { ok: false, reason: "no_tab" };
      const pack = packMultiTabCapture(entries, {
        withText,
        budget: MULTI_TAB_BUDGET,
        focusMode: "tabs",
      });
      const primary = entries.find((e) => e.primary) || entries[0];
      const base = (primary && primary.one) || {
        pageUrl: (primary && primary.url) || "",
        pageTitle: (primary && primary.title) || "",
        injectable: primary ? primary.injectable !== false : true,
      };
      return {
        ...base,
        ok: true,
        ...pack,
      };
    } catch (e) {
      return { ok: false, reason: (e && e.message) || "capture_failed" };
    }
  }

  function scrubText(s) {
    if (typeof global.pcHubRedactSecretsInText === "function") {
      return global.pcHubRedactSecretsInText(s);
    }
    return String(s == null ? "" : s);
  }

  // API-only enrichment: UI transcript stays the user's clean text.
  // Secrets in page text must never reach the model (or bounce back into chat).
  function attachPageContextToAskMessages(messages, ctx) {
    if (!ctx || !ctx.ok || !ctx.pageUrl) return messages;
    const out = (messages || []).map((m) => ({
      role: m.role,
      content: scrubText(m.content),
    }));
    let last = -1;
    for (let i = out.length - 1; i >= 0; i--) {
      if (out[i].role === "user") {
        last = i;
        break;
      }
    }
    if (last < 0) return out;
    const focusMode = ctx.focusMode || "current";
    const banner =
      focusMode === "all"
        ? "[All open tabs in this window — attached by Browser Hub. Scope is every tab listed below, not only the front tab.]"
        : focusMode === "tabs"
          ? "[Attached browser tab(s) — selected in Browser Hub. Prefer these over asking the user for a URL.]"
          : "[Active browser tab — attached by Browser Hub. Prefer this over asking the user for a URL.]";
    const parts = [out[last].content, "", "---", banner];
    const multi = focusMode === "all" || focusMode === "tabs";
    const bodyCap = multi ? MULTI_TAB_BUDGET : 12000;
    if (multi) {
      if (ctx.coverageSummary) {
        parts.push("", `Coverage: ${ctx.coverageSummary}`);
      }
      if (ctx.coverageLedger) {
        parts.push("", "Tab coverage ledger:", String(ctx.coverageLedger).slice(0, 8000));
      } else if (ctx.allTabsList) {
        parts.push("", "Tabs in this window:", String(ctx.allTabsList).slice(0, 6000));
      }
    } else {
      parts.push(`URL: ${ctx.pageUrl}`, `Title: ${scrubText(ctx.pageTitle || "(untitled)")}`);
      if (ctx.allTabsList) {
        parts.push("", "Tabs in this window:", String(ctx.allTabsList).slice(0, 6000));
      }
    }
    if (ctx.injectable === false && !multi) {
      parts.push(
        "Note: this tab cannot be read by the extension (browser internal page).",
        "Propose `/scrape` if you need page text. Do not invent the deliverable from URL/title alone."
      );
    } else if (ctx.text) {
      parts.push(
        "",
        multi ? "Page text from each tab:" : "Page text excerpt:",
        scrubText(String(ctx.text).slice(0, bodyCap))
      );
    } else if (ctx.withTextRequested) {
      parts.push(
        "",
        ctx.gdocHint
          ? `Page text: (unavailable) ${ctx.gdocHint} Propose \`/scrape\` if you need page text. Do not invent the deliverable from URL/title alone.`
          : "Page text: (could not extract — tab not injectable or extract failed. Propose `/scrape` if you need page text. Do not invent the deliverable from URL/title alone.)"
      );
    }
    out[last] = { role: "user", content: parts.join("\n") };
    return out;
  }

  global.pcHubJobIntent = jobIntent;
  global.pcHubParseSlashJob = parseSlashJob;
  global.pcHubRunBrowserJob = runBrowserJob;
  global.pcHubParseBrowserJob = parseJob;
  global.pcHubFilterLinks = filterLinks;
  global.pcHubGetTabSignals = getTabSignals;
  global.pcHubTabIsInjectable = tabIsInjectable;
  global.pcHubWantsPageContext = wantsPageContext;
  global.pcHubSkipsPageContext = skipsPageContext;
  global.pcHubPageDeixis = pageDeixis;
  global.pcHubAllowsPageBlindProceed = allowsPageBlindProceed;
  global.pcHubPageBlindRecoveryNeeded = pageBlindRecoveryNeeded;
  global.pcHubPageBlindRecoveryChips = pageBlindRecoveryChips;
  global.pcHubPageBlindRecoveryMessage = pageBlindRecoveryMessage;
  global.pcHubPackMultiTabCapture = packMultiTabCapture;
  global.pcHubCaptureActivePageContext = captureActivePageContext;
  global.pcHubCaptureAllTabsContext = captureAllTabsContext;
  global.pcHubCaptureTabsByIds = captureTabsByIds;
  global.pcHubAttachPageContextToAskMessages = attachPageContextToAskMessages;
  global.pcHubParseGoogleDocId = parseGoogleDocId;
  global.pcHubLooksLikeDocsChromeShell = looksLikeDocsChromeShell;
  global.pcHubFetchGoogleDocPlainText = fetchGoogleDocPlainText;
})(typeof globalThis !== "undefined" ? globalThis : window);
