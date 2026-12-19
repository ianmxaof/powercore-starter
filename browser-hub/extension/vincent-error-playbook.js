/**
 * Error playbook (Hub mirror of vault/rotator/error_playbook.py).
 * Prefer result.playbook from Vault; otherwise derive from error + failover_log.
 */
(function (global) {
  "use strict";

  const PROVIDER_RE =
    /\b(featherless|openrouter|groq|cerebras|mistral|venice|deepseek|gemini|local|orcarouter|nvidia|together)\b/i;

  function blobFrom(error, failoverLog) {
    const parts = [String(error || "")];
    const log = Array.isArray(failoverLog) ? failoverLog : [];
    for (let i = 0; i < log.length; i++) {
      if (typeof log[i] === "string" && log[i].trim()) parts.push(log[i]);
    }
    return parts.join("\n").toLowerCase();
  }

  function providerFromBlob(blob) {
    const m = String(blob || "").match(PROVIDER_RE);
    return m ? m[1].toLowerCase() : null;
  }

  function classifyPlaybook(error, failoverLog) {
    const err = String(error || "").trim();
    const errL = err.toLowerCase();
    const blob = blobFrom(error, failoverLog);

    if (errL === "rotator_locked" || blob.indexOf("rotator_locked") >= 0) return "rotator_locked";
    if (blob.indexOf("image_too_large") >= 0 || blob.indexOf("image too large") >= 0) return "image_too_large";
    if (
      blob.indexOf("fallback_to_auto is off") >= 0 ||
      (blob.indexOf("fixed hop") >= 0 && blob.indexOf("fallback") >= 0 && blob.indexOf("off") >= 0)
    ) {
      return "fallback_off";
    }
    if (blob.indexOf("max_auto_hops") >= 0) return "max_hops";
    const log = Array.isArray(failoverLog) ? failoverLog : [];
    const coolN = log.filter((l) => String(l).toLowerCase().indexOf("skipped (cooldown)") >= 0).length;
    const failN = log.filter((l) => String(l).toLowerCase().indexOf("failed:") >= 0).length;
    if (coolN >= Math.max(1, failN) && blob.indexOf("skipped (cooldown)") >= 0) return "cooldown";
    if (blob.indexOf("rate_limit") >= 0 || /\b429\b/.test(blob)) return "rate_limit";
    if (blob.indexOf("no_credit") >= 0 || /\b402\b/.test(blob) || blob.indexOf("billing") >= 0 || blob.indexOf("quota") >= 0) {
      return "no_credit";
    }
    if (blob.indexOf("model_not_found") >= 0 || /\b404\b/.test(blob) || blob.indexOf("not found") >= 0) {
      return "model_not_found";
    }
    if (/\b401\b|\b403\b|unauthorized|forbidden|invalid.?api.?key|\bauth\b/.test(blob) && blob.indexOf("quota") < 0) {
      return "auth";
    }
    if (blob.indexOf("timeout") >= 0 || blob.indexOf("timed out") >= 0) return "timeout";
    if (/\b5\d\d\b|server error|connection refused|connect/.test(blob)) return "server";
    if (blob.indexOf("empty content") >= 0 || errL === "empty response") return "empty";
    if (blob.indexOf("fixed_provider") >= 0 || blob.indexOf("no matching hop") >= 0 || blob.indexOf("no key") >= 0) {
      return "no_provider";
    }
    if (blob.indexOf("skipped (cooldown)") >= 0) return "cooldown";
    return "other";
  }

  function playbookFor(error, failoverLog, provider) {
    const err = String(error || "").trim();
    const id = classifyPlaybook(error, failoverLog);
    const blob = blobFrom(error, failoverLog);
    const prov = (provider || providerFromBlob(blob) || "").trim().toLowerCase() || null;
    const who = prov || "that provider";
    const whoCap = who.charAt(0).toUpperCase() + who.slice(1);

    const catalog = {
      rate_limit: {
        title: "Rate limited",
        message:
          whoCap +
          " asked you to slow down (HTTP 429). Vincent may retry once, then cool that hop for about 2 minutes.",
        actions: [
          "Wait ~2 minutes, then send again",
          "Switch Hub/Vincent route to Auto so another key can answer",
          "Or pick a different provider in the Vincent dropdown",
        ],
      },
      no_credit: {
        title: "No credit / plan exhausted",
        message: whoCap + " refused the call (quota, billing, or plan limit).",
        actions: [
          "Check that provider’s dashboard for balance or plan status",
          "Switch to Auto or pin another keyed provider",
          "Update or replace the API key in Vault → Secrets if it expired",
        ],
      },
      auth: {
        title: "API key rejected",
        message: whoCap + " returned an auth error (bad or missing key).",
        actions: [
          "Open Vault → Secrets and confirm the key for that provider",
          "Re-paste the key if it was rotated",
          "Use Auto until the key is fixed",
        ],
      },
      model_not_found: {
        title: "Model not found",
        message:
          whoCap +
          " does not serve that model id (404/422), or the sticky model name is stale.",
        actions: [
          "Pick another model in Vincent settings (the provider may have renamed it)",
          "Then set it as the fixed route",
          "Avoid Hub’s provider-only dropdown alone — it may keep an old default id",
        ],
      },
      timeout: {
        title: "Timed out",
        message: "No timely reply from " + who + ". Network or a slow model.",
        actions: [
          "Try again once",
          "Switch to Auto or a faster provider (e.g. groq)",
          "If it keeps happening, check VPN / local offline blockers",
        ],
      },
      server: {
        title: "Provider or network error",
        message: whoCap + " or the path to it failed (5xx / connection).",
        actions: [
          "Retry in a minute",
          "Switch to Auto so another hop can try",
          "Confirm Vault daemon is online (tray status)",
        ],
      },
      empty: {
        title: "Empty reply",
        message: whoCap + " returned no text.",
        actions: ["Send again with a shorter prompt", "Try another model on that provider", "Switch to Auto"],
      },
      cooldown: {
        title: "Hops cooling down",
        message:
          "Recent failures put one or more providers on a short cooldown (rate limit ~2 min; auth/credit much longer).",
        actions: [
          "Wait for the cooldown, then retry",
          "Pick a provider that is not cooling in the Vincent dropdown",
          "After fixing a key, send again — cooldowns clear on success",
        ],
      },
      max_hops: {
        title: "Auto hop budget used up",
        message: "Vincent tried several providers and stopped at max_auto_hops.",
        actions: [
          "Pin a known-good provider/model and stay Fixed for a bit",
          "Raise max_auto_hops in Vincent prefs only if you mean to",
          "Fix or un-exclude keys that keep failing in the log",
        ],
      },
      fallback_off: {
        title: "Fixed route failed (no Auto fallback)",
        message:
          "The pinned provider/model failed, and “fall back to Auto” is off — so Vincent stopped instead of trying other keys.",
        actions: [
          "Turn on Fall back to Auto if fixed fails (Vincent settings / prefs)",
          "Or fix the pinned model id in Vincent settings",
          "Or switch the Hub dropdown to Auto for this chat",
        ],
      },
      rotator_locked: {
        title: "Auto unavailable",
        message: "Auto failover is not available in this build.",
        actions: [
          "Pick a single provider in the Vincent dropdown",
          "Add another LLM key in Vault → Secrets, then try Auto again",
        ],
      },
      image_too_large: {
        title: "Image too large",
        message: "The attached screenshot/image exceeds the size budget for this hop.",
        actions: ["Attach a smaller crop or lower-resolution image", "Or ask with OCR/text only (no vision)"],
      },
      no_provider: {
        title: "No usable LLM hop",
        message: "No keyed OpenAI-compatible provider matched the route.",
        actions: [
          "Add or unlock an LLM API key in Vault → Secrets",
          "Send again so Vincent picks up the key",
          "Pick Auto or a provider that shows has_key in Hub",
        ],
      },
      other: {
        title: "Couldn’t complete the ask",
        message: err || "Vincent hit an error without a specific class.",
        actions: [
          "Read the detail lines below (if any)",
          "Switch to Auto and retry",
          "If it repeats, copy the error into a bug report",
        ],
      },
    };

    const row = catalog[id] || catalog.other;
    return {
      id,
      title: row.title,
      message: row.message,
      actions: (row.actions || []).slice(),
      provider: prov,
    };
  }

  function formatPlaybookText(playbook) {
    if (!playbook || !playbook.title) return "";
    const lines = [String(playbook.title)];
    if (playbook.message) {
      lines.push("");
      lines.push(String(playbook.message));
    }
    const acts = Array.isArray(playbook.actions) ? playbook.actions.filter(Boolean) : [];
    if (acts.length) {
      lines.push("");
      lines.push("What to do:");
      for (let i = 0; i < Math.min(acts.length, 5); i++) {
        lines.push("• " + acts[i]);
      }
    }
    return lines.join("\n").trim();
  }

  function resolvePlaybook(result) {
    if (result && result.playbook && result.playbook.title) return result.playbook;
    return playbookFor(
      result && result.error,
      result && result.failover_log,
      result && result.hop && result.hop.provider
    );
  }

  global.pcHubClassifyAskPlaybook = classifyPlaybook;
  global.pcHubAskPlaybookFor = playbookFor;
  global.pcHubFormatAskPlaybook = formatPlaybookText;
  global.pcHubResolveAskPlaybook = resolvePlaybook;
})(typeof globalThis !== "undefined" ? globalThis : window);
