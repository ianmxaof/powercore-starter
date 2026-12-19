// Scrub API-key-shaped tokens from Hub chat / page context / model replies.
// Never leave a full secret in the transcript or in payloads sent to the LLM.
// Do NOT treat snake_case identifiers, file paths, or letter-only words as secrets
// (that was mangling repo-trust JSON and mid-sentence model text into undocu…lity).

(function (global) {
  const SECRET_PREFIX =
    /^(sk-|pk_|r8_|ghp_|gho_|github_pat_|xox[baprs]-|AIza|AQ\.|tskey-|csk-|nvapi-|gsk_|sk-ant-|sk-or-|fe_oa_|doo_v1_|do_oa_|vck_)/i;

  function valuePreview(value) {
    const v = String(value || "");
    if (v.length <= 12) return v.length > 2 ? `${v.slice(0, 2)}…` : "…";
    return `${v.slice(0, 6)}…${v.slice(-4)}`;
  }

  function looksLikePathOrIdentifier(t) {
    // Paths use / or \ but not base64 padding (+/=). Don't treat Ab…+/== as a path.
    if ((t.includes("/") || t.includes("\\")) && !/[+=]/.test(t)) return true;
    // snake_case / kebab-case product & scanner names (undocumented_capability, …)
    if (/^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$/.test(t)) return true;
    if (/^[a-z][a-z0-9]*(?:-[a-z0-9]+)+$/.test(t)) return true;
    // Plain CamelCase / PascalCase identifiers without digits
    if (/^[A-Za-z][A-Za-z0-9]{0,63}$/.test(t) && !/\d/.test(t)) return true;
    return false;
  }

  function looksLikeSecretToken(value) {
    const t = String(value || "").trim();
    if (t.length < 12 || t.length > 600) return false;
    if (/\s/.test(t)) return false;
    if (/\.\.\.|…/.test(t)) return false;
    if (/^https?:\/\//i.test(t)) return false;
    if (SECRET_PREFIX.test(t)) return true;
    // basic-auth style user:token
    if (/^[A-Za-z0-9_-]{6,}:[A-Za-z0-9._\-+/=]{16,}$/.test(t)) return true;
    if (looksLikePathOrIdentifier(t)) return false;
    // Opaque blobs: long, mixed letters+digits (real keys / base64), not words
    if (t.length >= 24 && /^[A-Za-z0-9._\-+/=]+$/.test(t)) {
      if (/\d/.test(t) && /[A-Za-z]/.test(t)) return true;
    }
    return false;
  }

  function redactSecretsInText(text) {
    const raw = String(text == null ? "" : text);
    if (!raw) return raw;
    // Tokenize on whitespace and common wrappers; rebuild with redacted tokens.
    return raw.replace(/[^\s"'`<>]+/g, (tok) => {
      const cleaned = tok.replace(/^['"`(\[{<]+|[)'"`\]}>.,;:!?]+$/g, "");
      if (looksLikeSecretToken(cleaned)) {
        return tok.replace(cleaned, valuePreview(cleaned));
      }
      return tok;
    });
  }

  function sanitizeMessages(messages) {
    return (messages || []).map((m) => {
      if (!m || typeof m !== "object") return m;
      const out = { ...m };
      if (typeof out.content === "string") out.content = redactSecretsInText(out.content);
      if (typeof out.thinking === "string") out.thinking = redactSecretsInText(out.thinking);
      return out;
    });
  }

  global.pcHubLooksLikeSecretToken = looksLikeSecretToken;
  global.pcHubSecretValuePreview = valuePreview;
  global.pcHubRedactSecretsInText = redactSecretsInText;
  global.pcHubSanitizeMessages = sanitizeMessages;

  if (typeof module !== "undefined" && module.exports) {
    module.exports = {
      looksLikeSecretToken,
      valuePreview,
      redactSecretsInText,
      sanitizeMessages,
    };
  }
})(typeof globalThis !== "undefined" ? globalThis : window);
