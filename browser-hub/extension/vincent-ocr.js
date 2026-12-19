// Lazy OCR for Vincent image attach. Uses vendored Tesseract when present;
// otherwise returns ocr_unavailable so ask can still use vision / empty OCR.

(function (global) {
  let workerPromise = null;

  function vendorBase() {
    try {
      if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.getURL) {
        return chrome.runtime.getURL("vendor/tesseract/");
      }
    } catch (_) {}
    return "vendor/tesseract/";
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      if (typeof document === "undefined") {
        reject(new Error("no_document"));
        return;
      }
      const existing = document.querySelector(`script[data-pc-hub-ocr="${src}"]`);
      if (existing) {
        resolve();
        return;
      }
      const s = document.createElement("script");
      s.src = src;
      s.async = true;
      s.dataset.pcHubOcr = src;
      s.onload = () => resolve();
      s.onerror = () => reject(new Error("ocr_script_load_failed"));
      document.head.appendChild(s);
    });
  }

  async function ensureWorker() {
    if (workerPromise) return workerPromise;
    workerPromise = (async () => {
      const base = vendorBase();
      // Expect UMD build dropped by scripts/fetch-tesseract.ps1
      await loadScript(`${base}tesseract.min.js`);
      const Tesseract = global.Tesseract;
      if (!Tesseract || typeof Tesseract.createWorker !== "function") {
        throw new Error("ocr_unavailable");
      }
      const worker = await Tesseract.createWorker("eng", 1, {
        workerPath: `${base}worker.min.js`,
        corePath: `${base}tesseract-core.wasm.js`,
        langPath: base,
      });
      return worker;
    })().catch((e) => {
      workerPromise = null;
      throw e;
    });
    return workerPromise;
  }

  function normalizeOcrText(text) {
    return String(text || "")
      .replace(/\r\n/g, "\n")
      .split("\n")
      .map((line) => line.replace(/[ \t]+$/g, "").replace(/^[ \t]+/g, "").trimEnd())
      .join("\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  async function ocrImage(dataUrl, opts) {
    const url = String(dataUrl || "");
    if (!url.startsWith("data:image/")) {
      return { ok: false, text: "", error: "not_an_image_data_url" };
    }
    const timeoutMs = Math.min(Math.max(Number((opts && opts.timeoutMs) || 45000), 5000), 120000);
    try {
      const worker = await ensureWorker();
      const result = await Promise.race([
        worker.recognize(url),
        new Promise((_, reject) => {
          setTimeout(() => reject(new Error("ocr_timeout")), timeoutMs);
        }),
      ]);
      const text = normalizeOcrText(result && result.data && result.data.text);
      const confidence =
        result && result.data && typeof result.data.confidence === "number"
          ? result.data.confidence
          : null;
      return { ok: true, text, confidence };
    } catch (e) {
      const err = (e && e.message) || "ocr_failed";
      return {
        ok: false,
        text: "",
        error:
          err === "ocr_timeout"
            ? "ocr_timeout"
            : err === "ocr_unavailable" || /ocr_/i.test(err)
              ? "ocr_unavailable"
              : err,
      };
    }
  }

  global.pcHubOcrImage = ocrImage;
  global.pcHubNormalizeOcrText = normalizeOcrText;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { normalizeOcrText, ocrImage };
  }
})(typeof globalThis !== "undefined" ? globalThis : window);
