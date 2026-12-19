// Injected on demand via chrome.scripting.executeScript — not a persistent content script.
// Generic page tools for Vincent browser jobs. No site-specific product logic.

(function () {
  if (window.__pcHubPageToolsInstalled) return;
  window.__pcHubPageToolsInstalled = true;

  function absUrl(href) {
    try {
      return new URL(href, location.href).href;
    } catch (_) {
      return "";
    }
  }

  function visible(el) {
    if (!el || !(el instanceof Element)) return false;
    const st = window.getComputedStyle(el);
    if (st.display === "none" || st.visibility === "hidden" || st.opacity === "0") return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function textOf(el) {
    return String((el && (el.innerText || el.textContent)) || "")
      .replace(/\s+/g, " ")
      .trim();
  }

  window.pcHubExtractPage = function pcHubExtractPage(opts) {
    const o = opts || {};
    const wantLinks = o.links !== false;
    const wantMedia = o.media !== false;
    const wantText = !!o.text;
    const maxLinks = Math.min(Math.max(Number(o.maxLinks) || 400, 1), 800);
    const maxMedia = Math.min(Math.max(Number(o.maxMedia) || 400, 1), 800);

    const pageUrl = location.href;
    const pageTitle = document.title || "";
    const host = location.hostname;

    const links = [];
    const seenHref = new Set();
    if (wantLinks) {
      document.querySelectorAll("a[href]").forEach((a) => {
        if (links.length >= maxLinks) return;
        const href = absUrl(a.getAttribute("href"));
        if (!href || !/^https?:/i.test(href)) return;
        if (href.startsWith("javascript:") || href.startsWith("mailto:")) return;
        if (seenHref.has(href)) return;
        seenHref.add(href);
        let external = false;
        try {
          external = new URL(href).hostname !== host;
        } catch (_) {}
        const label = textOf(a).slice(0, 160);
        links.push({
          href,
          text: label,
          external,
          offerish: /\/(go|click|out|offer|aff|track|redirect|r)\b/i.test(href) || /[?&](aff|offer|click|ref|utm_)/i.test(href),
        });
      });
    }

    const media = [];
    const seenSrc = new Set();
    function addMedia(type, src, width, height) {
      if (!src || seenSrc.has(src) || media.length >= maxMedia) return;
      if (!/^https?:/i.test(src) && !src.startsWith("blob:") && !src.startsWith("data:")) return;
      seenSrc.add(src);
      const lower = src.toLowerCase().split("?")[0];
      let ext = "";
      const m = lower.match(/\.([a-z0-9]{2,5})$/);
      if (m) ext = m[1];
      media.push({ type, src, ext, width: width || 0, height: height || 0 });
    }

    if (wantMedia && window.pcHubMediaScan) {
      // Same scanner as the Gallery tab (media-scan-lib.js is injected first).
      window.pcHubMediaScan
        .scanDocument(document, { minSize: 32, maxItems: maxMedia, canvas: false })
        .items.forEach((m) => addMedia(m.type, m.src, m.width, m.height));
    } else if (wantMedia) {
      document.querySelectorAll("img").forEach((img) => {
        const src = img.currentSrc || img.src;
        if (src && (img.naturalWidth || 0) >= 32 && (img.naturalHeight || 0) >= 32) {
          addMedia("image", src, img.naturalWidth, img.naturalHeight);
        }
      });
      document.querySelectorAll("video").forEach((video) => {
        const src = video.currentSrc || video.src;
        if (src) addMedia("video", src, video.videoWidth, video.videoHeight);
        video.querySelectorAll("source").forEach((s) => {
          if (s.src) addMedia("video", s.src, video.videoWidth, video.videoHeight);
        });
      });
      document.querySelectorAll("source[src], a[href]").forEach((el) => {
        const src = el.src || el.href || "";
        if (/\.(webm|mp4|gif|png|jpe?g|webp|mkv|mov)(\?|$)/i.test(src)) {
          addMedia(/\.(webm|mp4|mkv|mov)(\?|$)/i.test(src) ? "video" : "image", absUrl(src) || src, 0, 0);
        }
      });
    }

    let text = "";
    if (wantText) {
      const root = document.querySelector("main, article, [role='main'], #content, .content") || document.body;
      const chunks = [];
      // API keys are often in inputs, <code>, or data-clipboard attrs — not in visible innerText.
      document.querySelectorAll("[data-clipboard-text], [data-copy], [data-clipboard]").forEach((el) => {
        const v =
          el.getAttribute("data-clipboard-text") ||
          el.getAttribute("data-copy") ||
          el.getAttribute("data-clipboard") ||
          "";
        if (v && String(v).trim().length >= 12) chunks.push(String(v).trim());
      });
      document.querySelectorAll("input, textarea").forEach((el) => {
        if (!(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement)) return;
        const typ = (el.type || "text").toLowerCase();
        if (typ === "hidden" || typ === "file" || typ === "checkbox" || typ === "radio") return;
        const v = String(el.value || "").trim();
        if (v.length >= 12) chunks.push(v);
      });
      document.querySelectorAll("code, pre, kbd, samp").forEach((el) => {
        const v = textOf(el);
        if (v.length >= 12 && v.length <= 600 && !/\s/.test(v)) chunks.push(v);
      });
      chunks.push(textOf(root));
      text = chunks.join("\n").slice(0, 16000);
    }

    return {
      pageUrl,
      pageTitle,
      links,
      media,
      text,
      linkCount: links.length,
      mediaCount: media.length,
    };
  };

  window.pcHubFindPagination = function pcHubFindPagination() {
    const cur = location.href;
    let curPage = null;
    try {
      const u = new URL(cur);
      const p = u.searchParams.get("page") || u.searchParams.get("p") || u.searchParams.get("pg");
      if (p && /^\d+$/.test(p)) curPage = Number(p);
    } catch (_) {}

    const nextCandidates = [];

    document.querySelectorAll('a[rel="next"]').forEach((a) => {
      if (visible(a)) nextCandidates.push({ el: a, score: 100, why: "rel=next" });
    });

    const clickables = document.querySelectorAll("a, button, [role='button'], [role='link']");
    clickables.forEach((el) => {
      if (!visible(el)) return;
      const t = textOf(el).toLowerCase();
      const aria = String(el.getAttribute("aria-label") || "").toLowerCase();
      const blob = t + " " + aria;
      let score = 0;
      if (/^(next|›|»|→|>)$/i.test(t.trim())) score += 80;
      if (/\bnext\b/.test(blob)) score += 50;
      if (/›|»|→/.test(t)) score += 30;
      if (/\bolder\b|\bmore\b/.test(blob)) score += 15;
      if (score > 0) nextCandidates.push({ el, score, why: "label:" + t.slice(0, 40) });
    });

    if (curPage != null) {
      const want = String(curPage + 1);
      document.querySelectorAll("a[href]").forEach((a) => {
        if (!visible(a)) return;
        const href = absUrl(a.getAttribute("href"));
        if (!href) return;
        try {
          const u = new URL(href);
          const p = u.searchParams.get("page") || u.searchParams.get("p") || u.searchParams.get("pg");
          if (p === want) nextCandidates.push({ el: a, score: 90, why: "page=" + want });
        } catch (_) {}
        if (textOf(a) === want) nextCandidates.push({ el: a, score: 70, why: "text page num" });
      });
    }

    nextCandidates.sort((a, b) => b.score - a.score);
    const best = nextCandidates[0];
    if (!best) return { hasNext: false, curPage, href: null, why: null };

    let href = null;
    if (best.el.tagName === "A" && best.el.getAttribute("href")) {
      href = absUrl(best.el.getAttribute("href"));
    }
    return {
      hasNext: true,
      curPage,
      href,
      why: best.why,
      score: best.score,
    };
  };

  window.pcHubClickPaginationNext = function pcHubClickPaginationNext() {
    const info = window.pcHubFindPagination();
    if (!info.hasNext) return { ok: false, reason: "no_next" };

    // Prefer navigating via href when present (more reliable than synthetic click on SPA junk).
    if (info.href && info.href !== location.href) {
      location.assign(info.href);
      return { ok: true, method: "assign", href: info.href, why: info.why };
    }

    const again = window.pcHubFindPagination();
    // Re-query a matching element to click
    let el = null;
    if (info.why === "rel=next") {
      el = document.querySelector('a[rel="next"]');
    }
    if (!el) {
      const clickables = Array.from(document.querySelectorAll("a, button, [role='button'], [role='link']")).filter(visible);
      el =
        clickables.find((n) => {
          const t = textOf(n).toLowerCase();
          return /^(next|›|»|→|>)$/i.test(t.trim()) || /\bnext\b/.test(t);
        }) || null;
    }
    if (!el) return { ok: false, reason: "no_clickable" };
    el.click();
    return { ok: true, method: "click", href: location.href, why: info.why };
  };

  window.pcHubScrollPage = function pcHubScrollPage() {
    const before = window.scrollY;
    window.scrollBy(0, Math.max(600, window.innerHeight * 0.9));
    return { ok: true, before, after: window.scrollY };
  };

  // ---- Guided actuation (click / type / select / wait) -----------------
  const SUBMITISH =
    /\b(submit|save|confirm|create|delete|remove|pay|purchase|send|publish|deploy|authorize|sign\s*in|log\s*in)\b/i;
  // Keep list + find in sync — SPAs often use role=tab / menuitem / aria-only labels.
  const CONTROL_SEL =
    "button, a[href], [role='button'], [role='link'], [role='tab'], [role='menuitem'], [role='menuitemcheckbox'], [role='option'], [role='switch'], [role='treeitem'], summary, input:not([type=hidden]), textarea, select";

  function labelFor(el) {
    if (!el) return "";
    const aria = String(el.getAttribute("aria-label") || "").trim();
    if (aria) return aria.slice(0, 120);
    const id = el.getAttribute("id");
    if (id) {
      const lab = document.querySelector(`label[for="${CSS.escape(id)}"]`);
      if (lab) return textOf(lab).slice(0, 120);
    }
    const wrapped = el.closest("label");
    if (wrapped) return textOf(wrapped).slice(0, 120);
    const name = el.getAttribute("name") || el.getAttribute("placeholder") || "";
    if (name) return String(name).slice(0, 120);
    return textOf(el).slice(0, 120);
  }

  function setNativeValue(el, value) {
    const proto =
      el instanceof HTMLTextAreaElement
        ? window.HTMLTextAreaElement.prototype
        : window.HTMLInputElement.prototype;
    const desc = Object.getOwnPropertyDescriptor(proto, "value");
    if (desc && desc.set) desc.set.call(el, value);
    else el.value = value;
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function findControl(spec) {
    const label = String((spec && (spec.label || spec.text)) || "")
      .trim()
      .toLowerCase();
    const role = String((spec && spec.role) || "").toLowerCase();
    const selector = (spec && spec.selector) || "";
    if (selector) {
      try {
        const el = document.querySelector(selector);
        if (el && visible(el)) return el;
      } catch (_) {}
    }
    const nodes = Array.from(document.querySelectorAll(CONTROL_SEL)).filter(visible);
    if (!label) return nodes[0] || null;
    let best = null;
    let bestScore = 0;
    nodes.forEach((el) => {
      const blob = (labelFor(el) + " " + textOf(el) + " " + (el.getAttribute("name") || "")).toLowerCase();
      if (!blob.includes(label) && blob !== label) {
        // fuzzy: all words present
        const words = label.split(/\s+/).filter(Boolean);
        if (!words.every((w) => blob.includes(w))) return;
      }
      let score = blob === label ? 100 : 50;
      if (role === "button" && (el.tagName === "BUTTON" || el.getAttribute("role") === "button")) score += 20;
      if (role === "textbox" && (el.tagName === "INPUT" || el.tagName === "TEXTAREA")) score += 20;
      if (el.tagName === "INPUT" && (el.type || "").toLowerCase() === "password" && /key|token|secret|password/.test(label))
        score += 30;
      if (score > bestScore) {
        bestScore = score;
        best = el;
      }
    });
    return best;
  }

  function isSubmitish(el, spec) {
    const blob = `${labelFor(el)} ${textOf(el)} ${(spec && spec.label) || ""}`;
    if (SUBMITISH.test(blob)) return true;
    if (el && el.tagName === "BUTTON" && (el.type || "").toLowerCase() === "submit") return true;
    if (el && el.tagName === "INPUT" && /submit|image/.test((el.type || "").toLowerCase())) return true;
    return false;
  }

  /** Inventory of visible controls (labels only — never field values). */
  window.pcHubListControls = function pcHubListControls(opts) {
    const o = opts || {};
    const max = Math.min(Math.max(Number(o.max) || 80, 1), 200);
    const out = [];
    const seen = new Set();
    document.querySelectorAll(CONTROL_SEL).forEach((el) => {
        if (out.length >= max || !visible(el)) return;
        const label = labelFor(el) || textOf(el).slice(0, 80);
        if (!label) return;
        const key = el.tagName + ":" + label.toLowerCase();
        if (seen.has(key)) return;
        seen.add(key);
        const typ = (el.getAttribute("type") || el.tagName || "").toLowerCase();
        out.push({
          tag: el.tagName.toLowerCase(),
          type: typ,
          label: label.slice(0, 120),
          submitish: isSubmitish(el, { label }),
          name: (el.getAttribute("name") || "").slice(0, 64),
        });
      });
    return { ok: true, pageUrl: location.href, pageTitle: document.title || "", controls: out };
  };

  /**
   * Run one actuation step. Never returns typed secret values — only previews / status.
   * step: { op: click|type|select|check|uncheck|wait|read_errors, label?, selector?, value?, ms? }
   */
  window.pcHubActuateStep = function pcHubActuateStep(step) {
    const s = step || {};
    const op = String(s.op || "").toLowerCase();
    if (op === "wait") {
      // Caller sleeps; in-page we only acknowledge.
      return { ok: true, op: "wait", ms: Number(s.ms) || 500 };
    }
    if (op === "read_errors") {
      const msgs = [];
      document.querySelectorAll("[role='alert'], .error, .errors, [aria-invalid='true']").forEach((el) => {
        const t = textOf(el);
        if (t) msgs.push(t.slice(0, 200));
      });
      return { ok: true, op: "read_errors", errors: msgs.slice(0, 20) };
    }
    const el = findControl(s);
    if (!el) return { ok: false, op, error: "control_not_found", label: s.label || null };
    const submitish = isSubmitish(el, s);
    if (submitish && !s.allowSubmit) {
      return {
        ok: false,
        op,
        error: "submit_blocked",
        label: labelFor(el),
        hint: "This control looks irreversible (Save/Submit/…). Pass allowSubmit after a final confirm.",
      };
    }
    try {
      if (op === "click") {
        el.focus();
        // React / SPA handlers often listen for pointer/mouse before click.
        try {
          el.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, cancelable: true }));
          el.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
        } catch (_) {}
        el.click();
        try {
          el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, cancelable: true }));
          el.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, cancelable: true }));
        } catch (_) {}
        return { ok: true, op, label: labelFor(el), submitish };
      }
      if (op === "type") {
        const raw = s.value == null ? "" : String(s.value);
        el.focus();
        setNativeValue(el, raw);
        const preview =
          raw.length <= 12 ? (raw.length > 2 ? raw.slice(0, 2) + "…" : "…") : `${raw.slice(0, 6)}…${raw.slice(-4)}`;
        return { ok: true, op, label: labelFor(el), value_preview: preview, length: raw.length };
      }
      if (op === "select") {
        if (!(el instanceof HTMLSelectElement)) return { ok: false, op, error: "not_select" };
        const want = String(s.value || "").toLowerCase();
        let matched = false;
        Array.from(el.options).forEach((opt) => {
          if (
            String(opt.value).toLowerCase() === want ||
            String(opt.text).toLowerCase() === want ||
            String(opt.text).toLowerCase().includes(want)
          ) {
            el.value = opt.value;
            matched = true;
          }
        });
        el.dispatchEvent(new Event("change", { bubbles: true }));
        return { ok: matched, op, label: labelFor(el), value: matched ? String(s.value).slice(0, 40) : null };
      }
      if (op === "check" || op === "uncheck") {
        const on = op === "check";
        if (el instanceof HTMLInputElement && (el.type === "checkbox" || el.type === "radio")) {
          if (el.checked !== on) el.click();
          return { ok: true, op, label: labelFor(el), checked: el.checked };
        }
        el.click();
        return { ok: true, op, label: labelFor(el) };
      }
      return { ok: false, op, error: "unknown_op" };
    } catch (e) {
      return { ok: false, op, error: String((e && e.message) || e) };
    }
  };

  window.pcHubActuateBatch = function pcHubActuateBatch(steps, opts) {
    const allowSubmit = !!(opts && opts.allowSubmit);
    const list = Array.isArray(steps) ? steps : [];
    const results = [];
    for (let i = 0; i < list.length; i++) {
      const step = { ...(list[i] || {}), allowSubmit };
      const r = window.pcHubActuateStep(step);
      results.push(r);
      if (!r.ok) break;
    }
    return { ok: results.every((r) => r.ok), results };
  };

  function redactExtracted(text) {
    if (typeof window.pcHubRedactSecretsInText === "function") {
      return window.pcHubRedactSecretsInText(text);
    }
    return String(text == null ? "" : text);
  }

  /** Secret-shaped token for Vault ingest (full value — never redact here). */
  function looksLikeApiKeyToken(value) {
    const t = String(value || "").trim();
    if (t.length < 12 || t.length > 600) return false;
    if (/\s/.test(t)) return false;
    if (/\.\.\.|…/.test(t)) return false;
    if (/^https?:\/\//i.test(t)) return false;
    if (/^sk_(live|test)_/i.test(t)) return false;
    if (
      /^(sk-(?!live_|test_)|sk_(?!live_|test_)|pk_|r8_|ghp_|gho_|github_pat_|xox[baprs]-|AIza|AQ\.|tskey-|csk-|nvapi-|gsk_|sk-ant-|sk-or-|fe_oa_|doo_v1_|do_oa_|vck_)/i.test(
        t
      )
    ) {
      return true;
    }
    if (/^[A-Za-z0-9_-]{6,}:[A-Za-z0-9._\-+/=]{16,}$/.test(t)) return true;
    if (/^[A-Za-z0-9._\-+/=]{16,}$/.test(t)) return true;
    return false;
  }

  function labelBlobNear(el) {
    if (!el || !(el instanceof Element)) return "";
    const bits = [];
    const id = el.getAttribute("id");
    if (id) {
      try {
        const esc = typeof CSS !== "undefined" && CSS.escape ? CSS.escape(id) : id.replace(/"/g, '\\"');
        const lab = document.querySelector(`label[for="${esc}"]`);
        if (lab) bits.push(textOf(lab));
      } catch (_) {}
    }
    const wrap = el.closest("label, .form-group, .field, [class*='key'], [class*='api'], section, article, li, tr, div");
    if (wrap) bits.push(textOf(wrap).slice(0, 240));
    let prev = el.previousElementSibling;
    for (let i = 0; i < 3 && prev; i++, prev = prev.previousElementSibling) {
      bits.push(textOf(prev).slice(0, 120));
    }
    const parent = el.parentElement;
    if (parent) {
      const kids = Array.from(parent.children || []);
      const idx = kids.indexOf(el);
      if (idx > 0) bits.push(textOf(kids[idx - 1]).slice(0, 120));
    }
    return bits.join(" ").toLowerCase();
  }

  function apiKeyLabelScore(blob) {
    const b = String(blob || "").toLowerCase();
    let score = 0;
    if (/\bapi[_\s-]?key\b/.test(b)) score += 80;
    if (/\b(secret|token|access[_\s-]?key|credential)\b/.test(b)) score += 40;
    if (/\b(copy|clipboard|reveal|show)\b/.test(b)) score += 15;
    if (/\b(password|otp|cvv|credit|card)\b/.test(b)) score -= 60;
    return score;
  }

  /**
   * Prefer labeled API-key fields / clipboard attrs / selection over raw page text.
   * Returns the full secret for Vault ingest (caller must not put it in chat).
   * Does not click Copy or read the system clipboard (no clipboard permission).
   */
  window.pcHubExtractApiKeyFromPage = function pcHubExtractApiKeyFromPage() {
    const pageUrl = location.href;
    const pageTitle = document.title || "";
    const candidates = [];

    function push(value, source, score) {
      const v = String(value || "").trim();
      if (!looksLikeApiKeyToken(v)) return;
      candidates.push({ value: v, source, score: score || 0 });
    }

    try {
      const sel = String(window.getSelection && window.getSelection() ? window.getSelection().toString() : "").trim();
      if (sel) push(sel, "selection", 120);
    } catch (_) {}

    document.querySelectorAll("[data-clipboard-text], [data-copy], [data-clipboard]").forEach((el) => {
      const v =
        el.getAttribute("data-clipboard-text") ||
        el.getAttribute("data-copy") ||
        el.getAttribute("data-clipboard") ||
        "";
      const score = 90 + apiKeyLabelScore(labelBlobNear(el) + " " + textOf(el));
      push(v, "data_clipboard", score);
    });

    document.querySelectorAll("input, textarea").forEach((el) => {
      if (!(el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement)) return;
      const typ = (el.type || "text").toLowerCase();
      if (typ === "hidden" || typ === "file" || typ === "checkbox" || typ === "radio" || typ === "submit") return;
      const v = String(el.value || "").trim();
      if (!v) return;
      let score = 50 + apiKeyLabelScore(labelBlobNear(el) + " " + (el.name || "") + " " + (el.placeholder || ""));
      if (typ === "password") score += 10;
      if (el.readOnly) score += 5;
      push(v, "input", score);
    });

    document.querySelectorAll("code, pre, kbd, samp").forEach((el) => {
      const v = textOf(el);
      if (v.length < 12 || v.length > 600 || /\s/.test(v)) return;
      push(v, "code", 40 + apiKeyLabelScore(labelBlobNear(el)));
    });

    // Heading / label "API KEY" → next long opaque token in nearby text.
    const walkerRoots = document.querySelectorAll("h1, h2, h3, h4, h5, label, th, dt, strong, span, p, div");
    walkerRoots.forEach((el) => {
      const lab = textOf(el);
      if (!/\bapi[_\s-]?key\b/i.test(lab) || lab.length > 80) return;
      const root = el.closest("section, article, form, li, tr, div") || el.parentElement || el;
      const blob = textOf(root).slice(0, 800);
      const tokens = blob.split(/\s+/).filter(Boolean);
      for (const tok of tokens) {
        const cleaned = tok.replace(/^['"`]+|['"`]+$/g, "");
        if (looksLikeApiKeyToken(cleaned)) {
          push(cleaned, "labeled_text", 70);
          break;
        }
      }
    });

    if (!candidates.length) {
      return { ok: false, error: "no_api_key", pageUrl, pageTitle, value: null, source: null };
    }
    candidates.sort((a, b) => b.score - a.score || b.value.length - a.value.length);
    const best = candidates[0];
    return {
      ok: true,
      value: best.value,
      source: best.source,
      score: best.score,
      pageUrl,
      pageTitle,
    };
  };

  function nearCopyPromptLabel(el) {
    if (!el) return false;
    const blob = (textOf(el) + " " + (el.getAttribute("aria-label") || "")).toLowerCase();
    return /\bcopy\b/.test(blob) && /\b(prompt|setup|system)\b/.test(blob);
  }

  function blockText(el) {
    if (!el) return "";
    if (el.tagName === "TEXTAREA" || el.tagName === "INPUT") {
      return String(el.value || "").trim();
    }
    if (el.getAttribute && el.getAttribute("data-clipboard-text")) {
      return String(el.getAttribute("data-clipboard-text") || "").trim();
    }
    return String(el.innerText || el.textContent || "")
      .replace(/\r\n/g, "\n")
      .trim();
  }

  /**
   * Prefer visible prompt/setup boxes (pre/code/textarea near “Copy … prompt”,
   * data-clipboard-text, selected text); fall back to bounded main text.
   * Always redacts secret-shaped tokens when secret-redact is present.
   * Layout-empty nodes (jsdom / offscreen) still qualify when they have text.
   */
  window.pcHubExtractPromptBlock = function pcHubExtractPromptBlock(opts) {
    const o = opts || {};
    const max = Math.min(Math.max(Number(o.max) || 8000, 200), 16000);
    const pageUrl = location.href;
    const pageTitle = document.title || "";

    function candidateOk(el) {
      if (!el || !(el instanceof Element)) return false;
      if (visible(el)) return true;
      const st = window.getComputedStyle(el);
      if (st.display === "none" || st.visibility === "hidden") return false;
      return !!(el.innerText || el.textContent || el.value || "").trim();
    }

    function pack(text, source) {
      const raw = String(text || "").trim();
      if (!raw) return null;
      return {
        ok: true,
        text: redactExtracted(raw).slice(0, max),
        source,
        pageUrl,
        pageTitle,
      };
    }

    // data-clipboard-text on Copy controls (selection comes after prompt boxes —
    // a stray highlight must not steal AWS-style “Copy … prompt” blocks).
    const clipNodes = Array.from(document.querySelectorAll("[data-clipboard-text]")).filter(candidateOk);
    for (const el of clipNodes) {
      const t = blockText(el);
      if (t.length >= 40) {
        const hit = pack(t, "data_clipboard");
        if (hit) return hit;
      }
    }

    // Copy … prompt button → nearest pre/code/textarea sibling or parent block
    const copyBtns = Array.from(
      document.querySelectorAll("button, a, [role='button'], [data-clipboard-text]")
    ).filter((el) => candidateOk(el) && nearCopyPromptLabel(el));
    for (const btn of copyBtns) {
      let found = null;
      const root = btn.closest("section, article, div, form, li") || btn.parentElement;
      if (root) {
        found =
          root.querySelector("pre, code, textarea") ||
          (root.parentElement && root.parentElement.querySelector("pre, code, textarea"));
      }
      if (!found) {
        let sib = btn.nextElementSibling;
        for (let i = 0; i < 4 && sib && !found; i++, sib = sib.nextElementSibling) {
          if (/^(PRE|CODE|TEXTAREA)$/.test(sib.tagName)) found = sib;
          else found = sib.querySelector && sib.querySelector("pre, code, textarea");
        }
      }
      if (found) {
        const t = blockText(found);
        if (t.length >= 40) {
          const hit = pack(t, "prompt_block");
          if (hit) return hit;
        }
      }
    }

    // Largest pre/code/textarea that looks like a prompt
    let best = null;
    let bestLen = 0;
    document.querySelectorAll("pre, code, textarea").forEach((el) => {
      if (!candidateOk(el)) return;
      const t = blockText(el);
      if (t.length < 40 || t.length < bestLen) return;
      const looksPrompt =
        /\b(you are|system|prompt|assistant|instructions|tools?)\b/i.test(t) || t.length >= 120;
      if (!looksPrompt) return;
      best = t;
      bestLen = t.length;
    });
    if (best) {
      const hit = pack(best, "prompt_block");
      if (hit) return hit;
    }

    try {
      const sel = String(window.getSelection && window.getSelection() ? window.getSelection().toString() : "").trim();
      if (sel.length >= 40) {
        const hit = pack(sel, "selection");
        if (hit) return hit;
      }
    } catch (_) {}

    const main =
      document.querySelector("main, article, [role='main']") || document.body;
    const fallback = textOf(main).slice(0, max);
    const hit = pack(fallback, "main_text");
    return hit || { ok: false, error: "empty", pageUrl, pageTitle, text: "" };
  };
})();
