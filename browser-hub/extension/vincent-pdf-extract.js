// Lazy PDF text extract for Vincent. Uses vendored pdf.js when present.
// Image-only / scanned PDFs: rasterize pages → existing Tesseract OCR.

(function (global) {
  let pdfjsReady = null;
  const DEFAULT_MAX_PAGES = 120;
  const DEFAULT_MAX_OCR_PAGES = 12;
  const OCR_RENDER_SCALE = 1.6;

  function vendorBase() {
    try {
      if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.getURL) {
        return chrome.runtime.getURL("vendor/pdfjs/");
      }
    } catch (_) {}
    return "vendor/pdfjs/";
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      if (typeof document === "undefined") {
        reject(new Error("no_document"));
        return;
      }
      const existing = document.querySelector(`script[data-pc-hub-pdfjs="${src}"]`);
      if (existing) {
        resolve();
        return;
      }
      const s = document.createElement("script");
      s.src = src;
      s.async = true;
      s.dataset.pcHubPdfjs = src;
      s.onload = () => resolve();
      s.onerror = () => reject(new Error("pdfjs_script_load_failed"));
      document.head.appendChild(s);
    });
  }

  async function ensurePdfjs() {
    if (pdfjsReady) return pdfjsReady;
    pdfjsReady = (async () => {
      const base = vendorBase();
      await loadScript(`${base}pdf.min.js`);
      const lib = global.pdfjsLib || global.pdfjs || null;
      if (!lib || typeof lib.getDocument !== "function") {
        throw new Error("pdfjs_unavailable");
      }
      if (lib.GlobalWorkerOptions) {
        lib.GlobalWorkerOptions.workerSrc = `${base}pdf.worker.min.js`;
      }
      return lib;
    })().catch((e) => {
      pdfjsReady = null;
      throw e;
    });
    return pdfjsReady;
  }

  function pageTextFromContent(content) {
    const items = (content && content.items) || [];
    let out = "";
    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      if (!it) continue;
      if (typeof it.str === "string" && it.str) {
        out += it.str;
        if (!/\s$/.test(it.str) && i + 1 < items.length) out += " ";
      }
      if (it.hasEOL) out += "\n";
    }
    return out
      .replace(/[ \t]+\n/g, "\n")
      .replace(/\n{3,}/g, "\n\n")
      .replace(/[ \t]{2,}/g, " ")
      .trim();
  }

  async function renderPageDataUrl(page, scale) {
    const s = scale || OCR_RENDER_SCALE;
    const viewport = page.getViewport({ scale: s });
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.floor(viewport.width));
    canvas.height = Math.max(1, Math.floor(viewport.height));
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) throw new Error("no_canvas");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    const task = page.render({ canvasContext: ctx, viewport });
    await task.promise;
    // Cap edge for OCR/vision budgets (~1280) while keeping readable type.
    const maxEdge = 1400;
    const edge = Math.max(canvas.width, canvas.height);
    if (edge > maxEdge) {
      const ratio = maxEdge / edge;
      const tw = Math.max(1, Math.round(canvas.width * ratio));
      const th = Math.max(1, Math.round(canvas.height * ratio));
      const c2 = document.createElement("canvas");
      c2.width = tw;
      c2.height = th;
      const ctx2 = c2.getContext("2d", { alpha: false });
      if (!ctx2) return canvas.toDataURL("image/jpeg", 0.82);
      ctx2.fillStyle = "#ffffff";
      ctx2.fillRect(0, 0, tw, th);
      ctx2.drawImage(canvas, 0, 0, tw, th);
      return c2.toDataURL("image/jpeg", 0.82);
    }
    return canvas.toDataURL("image/jpeg", 0.82);
  }

  async function ocrEmptyPages(pdfDoc, pages, opts) {
    const o = opts || {};
    const onStatus = typeof o.onStatus === "function" ? o.onStatus : null;
    const maxOcr = Math.min(
      Math.max(Number(o.maxOcrPages) || DEFAULT_MAX_OCR_PAGES, 1),
      40
    );
    if (typeof global.pcHubOcrImage !== "function") {
      return { pages, ocrUsed: false, ocrError: "ocr_unavailable" };
    }
    const out = pages.slice();
    let ocrUsed = false;
    let ocrError = null;
    const limit = Math.min(out.length, maxOcr);
    for (let i = 0; i < limit; i++) {
      if (out[i].text && out[i].text.trim()) continue;
      if (onStatus) onStatus(`OCR page ${out[i].page}… (${i + 1}/${limit})`);
      try {
        const page = await pdfDoc.getPage(out[i].page);
        const dataUrl = await renderPageDataUrl(page);
        if (i === 0 && !o.thumbDataUrl) o.thumbDataUrl = dataUrl;
        const ocr = await global.pcHubOcrImage(dataUrl, { timeoutMs: 90000 });
        if (ocr && ocr.ok && ocr.text && ocr.text.trim()) {
          out[i] = { page: out[i].page, text: ocr.text.trim(), via: "ocr" };
          ocrUsed = true;
        } else if (ocr && ocr.error) {
          ocrError = ocr.error;
        }
      } catch (e) {
        ocrError = (e && e.message) || "ocr_failed";
      }
    }
    return { pages: out, ocrUsed, ocrError, thumbDataUrl: o.thumbDataUrl || null };
  }

  /**
   * @param {ArrayBuffer|Uint8Array|Blob} data
   * @param {{maxPages?: number, maxOcrPages?: number, name?: string, onStatus?: function, ocrIfEmpty?: boolean}} [opts]
   */
  async function extractPdfText(data, opts) {
    const o = opts || {};
    const maxPages = Math.min(Math.max(Number(o.maxPages) || DEFAULT_MAX_PAGES, 1), 200);
    const name = String(o.name || "document.pdf");
    const onStatus = typeof o.onStatus === "function" ? o.onStatus : null;
    const ocrIfEmpty = o.ocrIfEmpty !== false;
    try {
      let bytes = data;
      if (typeof Blob !== "undefined" && data instanceof Blob) {
        bytes = await data.arrayBuffer();
      }
      if (onStatus) onStatus("Opening PDF…");
      const lib = await ensurePdfjs();
      const loadingTask = lib.getDocument({
        data: bytes instanceof ArrayBuffer ? new Uint8Array(bytes) : bytes,
        useSystemFonts: true,
      });
      const pdf = await loadingTask.promise;
      const pageCount = pdf.numPages || 0;
      const limit = Math.min(pageCount, maxPages);
      const pages = [];
      let thumbDataUrl = null;
      for (let i = 1; i <= limit; i++) {
        if (onStatus) onStatus(`Reading page ${i}/${limit}…`);
        const page = await pdf.getPage(i);
        const content = await page.getTextContent({ includeMarkedContent: true });
        const text = pageTextFromContent(content);
        pages.push({ page: i, text });
        if (i === 1) {
          try {
            thumbDataUrl = await renderPageDataUrl(page, 0.9);
          } catch (_) {}
        }
      }
      let ocrUsed = false;
      let ocrError = null;
      const anyText = pages.some((p) => p.text && p.text.trim());
      if (!anyText && ocrIfEmpty && pageCount > 0) {
        if (onStatus) onStatus("No text layer — running OCR…");
        const ocr = await ocrEmptyPages(pdf, pages, {
          maxOcrPages: o.maxOcrPages || DEFAULT_MAX_OCR_PAGES,
          onStatus,
          thumbDataUrl,
        });
        for (let i = 0; i < ocr.pages.length; i++) pages[i] = ocr.pages[i];
        ocrUsed = !!ocr.ocrUsed;
        ocrError = ocr.ocrError || null;
        if (ocr.thumbDataUrl) thumbDataUrl = ocr.thumbDataUrl;
      }
      const fullText = pages
        .map((p) => (p.text ? `[Page ${p.page}]\n${p.text}` : ""))
        .filter(Boolean)
        .join("\n\n")
        .trim();
      return {
        ok: true,
        name,
        pageCount,
        pagesExtracted: limit,
        truncated: pageCount > limit,
        pages,
        text: fullText,
        empty: !fullText,
        ocrUsed,
        ocrError: fullText ? null : ocrError,
        thumbDataUrl,
      };
    } catch (e) {
      const err = (e && e.message) || "pdf_extract_failed";
      return {
        ok: false,
        name,
        pageCount: 0,
        pages: [],
        text: "",
        empty: true,
        error:
          err === "pdfjs_unavailable" || /pdfjs_/i.test(err)
            ? "pdfjs_unavailable"
            : err === "pdfjs_script_load_failed"
              ? "pdfjs_unavailable"
              : err,
      };
    }
  }

  async function ingestPdfFile(file, opts) {
    if (!file || (typeof global.pcHubIsPdfFile === "function" && !global.pcHubIsPdfFile(file))) {
      if (!file) return { ok: false, error: "no_pdf" };
      const typ = String(file.type || "").toLowerCase();
      const name = String(file.name || "").toLowerCase();
      if (typ !== "application/pdf" && typ !== "application/x-pdf" && !/\.pdf$/i.test(name)) {
        return { ok: false, error: "no_pdf" };
      }
    }
    const maxBytes = 40 * 1024 * 1024;
    if (file.size && file.size > maxBytes) {
      return { ok: false, error: "pdf_too_large", bytes: file.size };
    }
    const extracted = await extractPdfText(file, {
      name: file.name || "document.pdf",
      maxPages: 120,
      maxOcrPages: 12,
      ocrIfEmpty: true,
      onStatus: opts && opts.onStatus,
    });
    if (!extracted.ok) return extracted;
    if (typeof global.pcHubSetPendingPdf === "function") {
      global.pcHubSetPendingPdf(extracted);
    }
    return extracted;
  }

  global.pcHubExtractPdfText = extractPdfText;
  global.pcHubIngestPdfFile = ingestPdfFile;
  global.pcHubPdfPageTextFromContent = pageTextFromContent;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { extractPdfText, ingestPdfFile, pageTextFromContent };
  }
})(typeof globalThis !== "undefined" ? globalThis : window);
