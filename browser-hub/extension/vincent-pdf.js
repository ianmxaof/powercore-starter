// Vincent Ask: PDF attach helpers (chunk + prompts). Extraction lives in vincent-pdf-extract.js.

(function (global) {
  const PDF_CHUNK_CHARS = 10000;
  const PDF_ASK_EXCERPT_CHARS = 12000;
  const PDF_MAX_MAP_CHUNKS = 12;

  function isPdfFile(file) {
    if (!file) return false;
    const typ = String(file.type || "").toLowerCase();
    if (typ === "application/pdf" || typ === "application/x-pdf") return true;
    const name = String(file.name || "").toLowerCase();
    return /\.pdf$/i.test(name);
  }

  /**
   * @param {{page:number, text:string}[]} pages
   * @param {{maxChars?: number}} [opts]
   * @returns {{text:string, fromPage:number, toPage:number}[]}
   */
  function chunkPdfText(pages, opts) {
    const maxChars = Math.max(2000, Number((opts && opts.maxChars) || PDF_CHUNK_CHARS));
    const list = Array.isArray(pages) ? pages : [];
    const chunks = [];
    let buf = [];
    let bufLen = 0;
    let fromPage = null;
    let toPage = null;

    function flush() {
      if (!buf.length) return;
      chunks.push({
        text: buf.join("\n\n"),
        fromPage: fromPage,
        toPage: toPage,
      });
      buf = [];
      bufLen = 0;
      fromPage = null;
      toPage = null;
    }

    for (const p of list) {
      const pageNum = Number(p && p.page) || 0;
      const raw = String((p && p.text) || "")
        .replace(/\r\n/g, "\n")
        .replace(/[ \t]+\n/g, "\n")
        .replace(/\n{3,}/g, "\n\n")
        .trim();
      if (!raw) continue;
      const block = `[Page ${pageNum}]\n${raw}`;
      if (buf.length && bufLen + block.length + 2 > maxChars) flush();
      if (!buf.length) fromPage = pageNum;
      toPage = pageNum;
      buf.push(block);
      bufLen += block.length + 2;
      // Single page larger than budget: still one chunk (caller truncates later if needed).
      if (bufLen > maxChars) flush();
    }
    flush();
    return chunks;
  }

  function buildAskUserContentFromPdf(deps) {
    const text = String((deps && deps.text) || "").trim();
    const pdf = deps && deps.pdf;
    const maxChars = Math.max(500, Number((deps && deps.maxChars) || PDF_ASK_EXCERPT_CHARS));
    const name = (pdf && pdf.name) || "document.pdf";
    const pageCount = pdf && pdf.pageCount != null ? Number(pdf.pageCount) : null;
    const full = String((pdf && pdf.text) || "").trim();
    const truncated = full.length > maxChars;
    const excerpt = truncated ? full.slice(0, maxChars) : full;
    const metaBits = [
      name,
      pageCount != null && Number.isFinite(pageCount) ? `${pageCount} pages` : null,
      truncated ? "truncated" : null,
    ].filter(Boolean);
    const ask =
      text ||
      (full
        ? "Please summarize the attached PDF."
        : "A PDF was attached but no text could be extracted.");
    if (!full) {
      return `${ask}\n\n[PDF: ${name} — no extractable text (scanned or encrypted).]`;
    }
    return `${ask}\n\n[PDF excerpt — ${metaBits.join(" · ")}]\n${excerpt}${
      truncated ? "\n\n…(truncated for this ask; say if you need another section.)" : ""
    }`;
  }

  function wantsPdfSummarize(text, opts) {
    const t = String(text || "").trim();
    const hasPdf = !!(opts && opts.hasPdf);
    if (!t && hasPdf) return true;
    if (!t) return false;
    if (
      /\b(summariz|summaris|overview|tl;?dr|digest|key\s+points|what('?s| is)\s+(in|this)\b)/i.test(
        t
      )
    ) {
      return true;
    }
    if (hasPdf && /^(go ahead|please|do it|yes)\.?$/i.test(t)) return true;
    return false;
  }

  function buildPdfMapPrompt(deps) {
    const name = (deps && deps.name) || "document.pdf";
    const fromPage = deps && deps.fromPage;
    const toPage = deps && deps.toPage;
    const chunkIndex = Number(deps && deps.chunkIndex) || 0;
    const chunkTotal = Number(deps && deps.chunkTotal) || 1;
    const body = String((deps && deps.text) || "").trim();
    return [
      `You are summarizing part of a PDF (${name}), chunk ${chunkIndex + 1}/${chunkTotal}, pages ${fromPage}–${toPage}.`,
      "Write a dense section summary: main claims, important numbers/names, and section purpose.",
      "Do not invent content that is not in the excerpt. Keep under 400 words.",
      "",
      "---",
      body,
    ].join("\n");
  }

  function buildPdfReducePrompt(deps) {
    const name = (deps && deps.name) || "document.pdf";
    const pageCount = deps && deps.pageCount;
    const sections = Array.isArray(deps && deps.sectionSummaries)
      ? deps.sectionSummaries.filter(Boolean)
      : [];
    const joined = sections
      .map((s, i) => `### Section ${i + 1}\n${String(s).trim()}`)
      .join("\n\n");
    return [
      `Combine these section summaries of "${name}"${
        pageCount != null ? ` (${pageCount} pages)` : ""
      } into one overall summary.`,
      "Include: (1) overall summary, (2) outline of major parts, (3) notable facts/numbers, (4) gaps or uncertainties if the excerpts were thin.",
      "Do not invent details that are not in the section summaries.",
      "",
      joined,
    ].join("\n");
  }

  function setPendingPdf(pdf) {
    global.__pcHubPendingPdf = pdf && (pdf.text != null || pdf.pages) ? pdf : null;
    return global.__pcHubPendingPdf;
  }

  function getPendingPdf() {
    return global.__pcHubPendingPdf || null;
  }

  function clearPendingPdf() {
    global.__pcHubPendingPdf = null;
  }

  const api = {
    isPdfFile,
    chunkPdfText,
    buildAskUserContentFromPdf,
    wantsPdfSummarize,
    buildPdfMapPrompt,
    buildPdfReducePrompt,
    setPendingPdf,
    getPendingPdf,
    clearPendingPdf,
    PDF_CHUNK_CHARS,
    PDF_ASK_EXCERPT_CHARS,
    PDF_MAX_MAP_CHUNKS,
  };

  global.pcHubIsPdfFile = isPdfFile;
  global.pcHubChunkPdfText = chunkPdfText;
  global.pcHubBuildAskUserContentFromPdf = buildAskUserContentFromPdf;
  global.pcHubWantsPdfSummarize = wantsPdfSummarize;
  global.pcHubBuildPdfMapPrompt = buildPdfMapPrompt;
  global.pcHubBuildPdfReducePrompt = buildPdfReducePrompt;
  global.pcHubSetPendingPdf = setPendingPdf;
  global.pcHubGetPendingPdf = getPendingPdf;
  global.pcHubClearPendingPdf = clearPendingPdf;
  global.pcHubPdfMaxMapChunks = PDF_MAX_MAP_CHUNKS;
  global.pcHubPdfChunkChars = PDF_CHUNK_CHARS;

  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
