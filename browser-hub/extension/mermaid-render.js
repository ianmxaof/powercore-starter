/**
 * Lazy Mermaid SVG render for Vincent Ask (gallery.html only).
 * markdown-subset emits <pre class="pc-md-mermaid">; this draws them after transcript paint.
 * Pending/streaming turns are skipped so incomplete fences do not thrash.
 */
(function (global) {
  let loadPromise = null;
  let initDone = false;

  function vendorUrl() {
    try {
      if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.getURL) {
        return chrome.runtime.getURL("vendor/mermaid/mermaid.min.js");
      }
    } catch (_) {
      /* ignore */
    }
    return "vendor/mermaid/mermaid.min.js";
  }

  function pcHubLoadMermaid() {
    if (global.mermaid && initDone) return Promise.resolve(global.mermaid);
    if (loadPromise) return loadPromise;
    loadPromise = new Promise((resolve, reject) => {
      if (global.mermaid) {
        try {
          global.mermaid.initialize({
            startOnLoad: false,
            securityLevel: "strict",
            theme: "dark",
          });
          initDone = true;
          resolve(global.mermaid);
          return;
        } catch (err) {
          reject(err);
          return;
        }
      }
      const s = document.createElement("script");
      s.src = vendorUrl();
      s.async = true;
      s.onload = () => {
        try {
          if (!global.mermaid) {
            reject(new Error("mermaid_unavailable"));
            return;
          }
          global.mermaid.initialize({
            startOnLoad: false,
            securityLevel: "strict",
            theme: "dark",
          });
          initDone = true;
          resolve(global.mermaid);
        } catch (err) {
          reject(err);
        }
      };
      s.onerror = () => reject(new Error("mermaid_load_failed"));
      (document.head || document.documentElement).appendChild(s);
    }).catch((err) => {
      loadPromise = null;
      throw err;
    });
    return loadPromise;
  }

  /**
   * @param {ParentNode|null|undefined} root
   * @returns {Promise<number>} count of nodes rendered (0 if none / skipped)
   */
  async function pcHubEnhanceMermaid(root) {
    const scope = root || document;
    if (!scope || !scope.querySelectorAll) return 0;
    const nodes = Array.from(scope.querySelectorAll("pre.pc-md-mermaid")).filter((n) => {
      if (n.getAttribute("data-pc-mermaid-done") === "1") return false;
      if (n.closest(".pc-ask-turn--pending")) return false;
      return true;
    });
    if (!nodes.length) return 0;
    try {
      const mermaid = await pcHubLoadMermaid();
      for (const n of nodes) n.setAttribute("data-pc-mermaid-done", "1");
      await mermaid.run({ nodes });
      return nodes.length;
    } catch (_) {
      for (const n of nodes) n.removeAttribute("data-pc-mermaid-done");
      return 0;
    }
  }

  global.pcHubLoadMermaid = pcHubLoadMermaid;
  global.pcHubEnhanceMermaid = pcHubEnhanceMermaid;
})(typeof window !== "undefined" ? window : globalThis);
