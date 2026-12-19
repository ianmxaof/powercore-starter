// Slow-cadence PowerCore product upsell micro-toasts.
// Cadence state lives in Vault ui.json via /v1/upsell/toast*; Hub only paints:
// a Windows notification (chrome.notifications) when allowed, else an in-panel card.

(function (global) {
  "use strict";

  const PC_HUB_UPSELL_HOST_ID = "pcUpsellToast";
  let pcHubUpsellTimer = null;
  let pcHubUpsellWarm = false;
  let pcHubUpsellBusy = false;

  function trustedStoreUrl(url) {
    try {
      const u = new URL(String(url || ""));
      if (u.protocol !== "https:") return null;
      const host = u.hostname.toLowerCase();
      if (host === "powercore.app" || host.endsWith(".powercore.app")) return u.href;
    } catch (_) {
      /* ignore */
    }
    return null;
  }

  async function ownedProductSlugs() {
    const owned = new Set();
    try {
      if (typeof pcHubVaultEntitlements === "function") {
        const ent = await pcHubVaultEntitlements();
        const list = (ent && Array.isArray(ent.owned) && ent.owned) || [];
        for (const id of list) {
          const s = String(id || "").trim();
          if (s) owned.add(s);
        }
      }
    } catch (_) {
      /* ignore */
    }
    return Array.from(owned);
  }

  function ensureHost() {
    let el = document.getElementById(PC_HUB_UPSELL_HOST_ID);
    if (el) return el;
    el = document.createElement("div");
    el.id = PC_HUB_UPSELL_HOST_ID;
    el.className = "pc-upsell-toast";
    el.hidden = true;
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    document.body.appendChild(el);
    return el;
  }

  function hideToast() {
    const el = document.getElementById(PC_HUB_UPSELL_HOST_ID);
    if (el) {
      el.hidden = true;
      el.innerHTML = "";
    }
  }

  async function ack(toastId, action) {
    const owned = await ownedProductSlugs();
    const payload = {
      toast_id: toastId || null,
      surface: "hub",
      owned,
      action: action || "shown",
    };
    if (action === "snooze") payload.snooze_hours = 24;
    try {
      await pcHubVaultFetch("/v1/upsell/toast/ack", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } catch (_) {
      /* offline — local schedule still backs off via timer */
    }
  }

  const PC_HUB_NOTIF_PREFIX = "pc-upsell:";
  const pcHubNotifToastIds = new Map();

  function notificationsApi() {
    const c = global.chrome;
    return c && c.notifications && typeof c.notifications.create === "function" ? c.notifications : null;
  }

  function permissionGranted(api) {
    if (typeof api.getPermissionLevel !== "function") return Promise.resolve(true);
    return new Promise((resolve) => {
      try {
        api.getPermissionLevel((level) => resolve(level === "granted"));
      } catch (_) {
        resolve(false);
      }
    });
  }

  let pcHubNotifListening = false;
  function listenForClose(api) {
    if (pcHubNotifListening || !api.onClosed) return;
    pcHubNotifListening = true;
    api.onClosed.addListener((id, byUser) => {
      if (!pcHubNotifToastIds.has(id)) return;
      const toastId = pcHubNotifToastIds.get(id);
      pcHubNotifToastIds.delete(id);
      if (byUser) ack(toastId, "dismiss");
    });
  }

  // Windows notification center via Chrome; background.js opens the link on click.
  async function showNative(toast, title, body, safeUrl) {
    const api = notificationsApi();
    if (!api || !(await permissionGranted(api))) return false;
    const id = PC_HUB_NOTIF_PREFIX + (toast.id || Date.now());
    const c = global.chrome;
    try {
      if (c.storage && c.storage.session) {
        await c.storage.session.set({ [id]: safeUrl || "" });
      }
      const created = await new Promise((resolve) => {
        api.create(
          id,
          {
            type: "basic",
            iconUrl: c.runtime.getURL("icons/icon128.png"),
            title,
            message: body,
            contextMessage: "PowerCore Browser Hub",
            priority: 0,
          },
          () => resolve(!(c.runtime && c.runtime.lastError))
        );
      });
      if (!created) return false;
    } catch (_) {
      return false;
    }
    listenForClose(api);
    pcHubNotifToastIds.set(id, toast.id);
    ack(toast.id, "shown");
    return true;
  }

  async function showToast(toast, durationMs) {
    if (!toast || !toast.title) return;
    if (await showNative(toast, String(toast.title).slice(0, 80), String(toast.body || "").slice(0, 280), trustedStoreUrl(toast.url))) {
      return;
    }
    showPanelToast(toast, durationMs);
  }

  function showPanelToast(toast, durationMs) {
    const host = ensureHost();
    const safeUrl = trustedStoreUrl(toast.url);
    const title = String(toast.title || "").slice(0, 80);
    const body = String(toast.body || "").slice(0, 280);
    const cta = String(toast.cta || "Learn more").slice(0, 48);
    const esc =
      typeof pcHubEscapeHtml === "function"
        ? pcHubEscapeHtml
        : (s) =>
            String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
              ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
            );

    host.innerHTML = `
      <div class="pc-upsell-toast__card">
        <div class="pc-upsell-toast__accent" aria-hidden="true"></div>
        <div class="pc-upsell-toast__body">
          <strong class="pc-upsell-toast__title">${esc(title)}</strong>
          <p class="pc-upsell-toast__text">${esc(body)}</p>
          <div class="pc-upsell-toast__actions">
            ${
              safeUrl
                ? `<a class="pc-upsell-toast__cta" href="${esc(safeUrl)}" target="_blank" rel="noopener noreferrer">${esc(cta)}</a>`
                : ""
            }
            <button type="button" class="pc-upsell-toast__dismiss" data-act="dismiss" title="Dismiss">×</button>
          </div>
        </div>
      </div>`;
    host.hidden = false;

    const dismiss = host.querySelector('[data-act="dismiss"]');
    if (dismiss) {
      dismiss.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        hideToast();
        // Dismiss = snooze a day + cycle past this tip.
        ack(toast.id, "dismiss");
      });
    }
    const ctaEl = host.querySelector(".pc-upsell-toast__cta");
    if (ctaEl) {
      ctaEl.addEventListener("click", () => {
        ack(toast.id, "shown");
      });
    }

    const ms = Math.max(2500, Math.min(Number(durationMs) || 9000, 20000));
    setTimeout(() => {
      if (!host.hidden) {
        hideToast();
        ack(toast.id, "shown");
      }
    }, ms);
  }

  async function tick() {
    if (pcHubUpsellBusy) return;
    pcHubUpsellBusy = true;
    try {
      const owned = await ownedProductSlugs();
      const q = new URLSearchParams({
        surface: "hub",
        owned: owned.join(","),
        warmed: pcHubUpsellWarm ? "true" : "false",
      });
      const res = await pcHubVaultFetch(`/v1/upsell/toast?${q}`, {});
      if (!res || !res.ok) return;
      const data = await res.json();
      if (data && data.toast) {
        await showToast(data.toast, data.duration_ms);
      }
      const interval = Math.max(60_000, Number(data && data.interval_ms) || 2_700_000);
      schedule(interval);
    } catch (_) {
      schedule(2_700_000);
    } finally {
      pcHubUpsellBusy = false;
    }
  }

  function schedule(ms) {
    if (pcHubUpsellTimer) clearTimeout(pcHubUpsellTimer);
    pcHubUpsellTimer = setTimeout(() => {
      tick();
    }, Math.max(30_000, Number(ms) || 2_700_000));
  }

  async function startUpsellToasts() {
    // Warm-up: don't pitch the second the panel opens.
    let warmup = 120_000;
    try {
      const owned = await ownedProductSlugs();
      const q = new URLSearchParams({
        surface: "hub",
        owned: owned.join(","),
        warmed: "false",
      });
      const res = await pcHubVaultFetch(`/v1/upsell/toast?${q}`, {});
      if (res && res.ok) {
        const data = await res.json();
        warmup = Math.max(15_000, Number(data && data.warmup_ms) || 120_000);
      }
    } catch (_) {
      /* keep default */
    }
    if (pcHubUpsellTimer) clearTimeout(pcHubUpsellTimer);
    pcHubUpsellTimer = setTimeout(() => {
      pcHubUpsellWarm = true;
      tick();
    }, warmup);
  }

  global.pcHubStartUpsellToasts = startUpsellToasts;
  global.pcHubHideUpsellToast = hideToast;
  global.pcHubShowUpsellToast = showToast;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => {
      startUpsellToasts();
    });
  } else {
    startUpsellToasts();
  }
})(typeof globalThis !== "undefined" ? globalThis : window);
