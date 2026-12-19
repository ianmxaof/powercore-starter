// Vincent Ask: paste/DnD one image, compress, build multimodal or text+OCR content.
// Never logs full data URLs. OCR/secrets handled by callers.

(function (global) {
  const MAX_EDGE = 1280;
  const JPEG_QUALITY = 0.75;
  const MAX_DATA_URL_CHARS = Math.floor(1.5 * 1024 * 1024);
  const VISION_RE =
    /vision|gpt-4o|gpt-4\.1|gpt-4-turbo|gpt-5|gemini-[123]|claude-[34]|llava|qwen2?-?vl|pixtral|moondream/i;

  let pendingImage = null; // { dataUrl, mime, width, height, bytes, name? }
  let pendingOcrText = null;

  function modelLooksVisionCapable(modelId) {
    const mid = String(modelId || "").trim();
    return !!mid && VISION_RE.test(mid);
  }

  function compressBounds() {
    return { maxEdge: MAX_EDGE, jpegQuality: JPEG_QUALITY, maxDataUrlChars: MAX_DATA_URL_CHARS };
  }

  function dataUrlByteLength(dataUrl) {
    const i = String(dataUrl || "").indexOf(",");
    if (i < 0) return String(dataUrl || "").length;
    const b64 = String(dataUrl).slice(i + 1);
    return Math.floor((b64.length * 3) / 4);
  }

  function loadImageFromBlob(blob) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(blob);
      const img = new Image();
      img.onload = () => {
        URL.revokeObjectURL(url);
        resolve(img);
      };
      img.onerror = () => {
        URL.revokeObjectURL(url);
        reject(new Error("image_decode_failed"));
      };
      img.src = url;
    });
  }

  async function compressImageBlob(blob, opts) {
    const o = opts || {};
    const maxEdge = Number(o.maxEdge) || MAX_EDGE;
    const quality = o.quality != null ? Number(o.quality) : JPEG_QUALITY;
    const maxChars = Number(o.maxDataUrlChars) || MAX_DATA_URL_CHARS;
    if (!blob || !(blob instanceof Blob)) {
      return { ok: false, error: "not_a_blob" };
    }
    const typ = String(blob.type || "").toLowerCase();
    if (typ && !/^image\/(png|jpe?g|webp|gif|bmp)$/i.test(typ)) {
      return { ok: false, error: "unsupported_type" };
    }
    try {
      const img = await loadImageFromBlob(blob);
      let w = img.naturalWidth || img.width || 0;
      let h = img.naturalHeight || img.height || 0;
      if (!w || !h) return { ok: false, error: "empty_dimensions" };
      const scale = Math.min(1, maxEdge / Math.max(w, h));
      const tw = Math.max(1, Math.round(w * scale));
      const th = Math.max(1, Math.round(h * scale));
      const canvas = document.createElement("canvas");
      canvas.width = tw;
      canvas.height = th;
      const ctx = canvas.getContext("2d");
      if (!ctx) return { ok: false, error: "no_canvas" };
      ctx.drawImage(img, 0, 0, tw, th);
      let dataUrl = canvas.toDataURL("image/jpeg", quality);
      if (dataUrl.length > maxChars) {
        dataUrl = canvas.toDataURL("image/jpeg", Math.max(0.45, quality - 0.2));
      }
      if (dataUrl.length > maxChars) {
        return { ok: false, error: "image_too_large", bytes: dataUrlByteLength(dataUrl) };
      }
      return {
        ok: true,
        dataUrl,
        mime: "image/jpeg",
        width: tw,
        height: th,
        bytes: dataUrlByteLength(dataUrl),
      };
    } catch (e) {
      return { ok: false, error: (e && e.message) || "compress_failed" };
    }
  }

  async function makeTinyThumbDataUrl(dataUrl, maxSide) {
    const side = maxSide || 96;
    const src = String(dataUrl || "");
    if (!src.startsWith("data:image/")) return null;
    try {
      const img = await new Promise((resolve, reject) => {
        const im = new Image();
        im.onload = () => resolve(im);
        im.onerror = () => reject(new Error("thumb_decode"));
        im.src = src;
      });
      const w = img.naturalWidth || img.width || side;
      const h = img.naturalHeight || img.height || side;
      const scale = Math.min(1, side / Math.max(w, h));
      const tw = Math.max(1, Math.round(w * scale));
      const th = Math.max(1, Math.round(h * scale));
      const canvas = document.createElement("canvas");
      canvas.width = tw;
      canvas.height = th;
      const ctx = canvas.getContext("2d");
      if (!ctx) return null;
      ctx.drawImage(img, 0, 0, tw, th);
      return canvas.toDataURL("image/jpeg", 0.6);
    } catch (_) {
      return null;
    }
  }

  function buildAskUserContent(deps) {
    const text = String((deps && deps.text) || "").trim();
    const ocrText = String((deps && deps.ocrText) || "").trim();
    const image = deps && deps.image;
    const visionOk = !!(deps && deps.visionOk);
    const ocrBlock = ocrText
      ? `\n\n[OCR from attached image]\n${ocrText.slice(0, 4000)}`
      : image
        ? "\n\n[OCR from attached image]\n(no text found)"
        : "";
    const body = `${text || (image ? "Please look at the attached image." : "")}${ocrBlock}`.trim();
    if (image && image.dataUrl && visionOk) {
      return [
        { type: "text", text: body || "Please look at the attached image." },
        {
          type: "image_url",
          image_url: { url: image.dataUrl, detail: "low" },
        },
      ];
    }
    if (image && image.dataUrl && !visionOk) {
      return `${body}\n\n[Image attached; current model cannot see pixels — using OCR text only.]`.trim();
    }
    return body;
  }

  function setPendingImage(img) {
    pendingImage = img && img.dataUrl ? img : null;
    if (!pendingImage) pendingOcrText = null;
    return pendingImage;
  }

  function getPendingImage() {
    return pendingImage;
  }

  function setPendingOcrText(t) {
    pendingOcrText = t == null ? null : String(t);
    return pendingOcrText;
  }

  function getPendingOcrText() {
    return pendingOcrText;
  }

  function clearPendingImage() {
    pendingImage = null;
    pendingOcrText = null;
  }

  function isImageFile(file) {
    if (!file) return false;
    const typ = String(file.type || "").toLowerCase();
    if (/^image\/(png|jpe?g|webp|gif|bmp)$/i.test(typ)) return true;
    const name = String(file.name || "").toLowerCase();
    return /\.(png|jpe?g|webp|gif|bmp)$/i.test(name);
  }

  async function ingestClipboardOrFiles(filesOrItems) {
    const files = [];
    if (filesOrItems && filesOrItems.length != null) {
      for (let i = 0; i < filesOrItems.length; i++) {
        const f = filesOrItems[i];
        if (f && f.kind === "file" && typeof f.getAsFile === "function") {
          const file = f.getAsFile();
          if (file && isImageFile(file)) files.push(file);
        } else if (f && isImageFile(f)) {
          files.push(f);
        }
      }
    }
    if (!files.length) return { ok: false, error: "no_image" };
    const compressed = await compressImageBlob(files[0]);
    if (!compressed.ok) return compressed;
    compressed.name = files[0].name || "screenshot.jpg";
    setPendingImage(compressed);
    return compressed;
  }

  global.pcHubModelLooksVisionCapable = modelLooksVisionCapable;
  global.pcHubCompressImageBlob = compressImageBlob;
  global.pcHubCompressBounds = compressBounds;
  global.pcHubBuildAskUserContent = buildAskUserContent;
  global.pcHubSetPendingImage = setPendingImage;
  global.pcHubGetPendingImage = getPendingImage;
  global.pcHubSetPendingOcrText = setPendingOcrText;
  global.pcHubGetPendingOcrText = getPendingOcrText;
  global.pcHubClearPendingImage = clearPendingImage;
  global.pcHubIngestClipboardOrFiles = ingestClipboardOrFiles;
  global.pcHubIsImageFile = isImageFile;
  global.pcHubMakeTinyThumbDataUrl = makeTinyThumbDataUrl;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = {
      modelLooksVisionCapable,
      compressBounds,
      buildAskUserContent,
      dataUrlByteLength,
      isImageFile,
      MAX_EDGE,
      MAX_DATA_URL_CHARS,
      JPEG_QUALITY,
    };
  }
})(typeof globalThis !== "undefined" ? globalThis : window);
