const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const {
  looksLikeSecretToken,
  valuePreview,
  redactSecretsInText,
  sanitizeMessages,
} = require(path.join(__dirname, "..", "extension", "secret-redact.js"));

// Fake keys: real provider prefixes + filler, so the redactor sees the shape of a key.
const KEY = "gsk_test_abcdef1234567890xyz"; // gitleaks:allow
const VCK = "vck_FAKEFAKEFAKEFAKEfakefakefakefake0000000000000000"; // gitleaks:allow
const FE = "fe_oa_testkey1234567890abcd"; // gitleaks:allow
const DOO = "doo_v1_abcdefghijklmnopqrstuvwxyz012345"; // gitleaks:allow

test("known prefixes look like secrets", () => {
  for (const k of [KEY, VCK, FE, DOO, "sk-proj-abcdefghijklmnopqrstuvwxyz"]) {
    assert.equal(looksLikeSecretToken(k), true, k);
  }
});

test("ordinary words are not secrets", () => {
  assert.equal(looksLikeSecretToken("hello"), false);
  assert.equal(looksLikeSecretToken("https://example.com/path"), false);
  assert.equal(looksLikeSecretToken("gsk_te…xyz"), false);
});

test("snake_case findings and paths are not secrets", () => {
  assert.equal(looksLikeSecretToken("undocumented_capability"), false);
  assert.equal(looksLikeSecretToken("structural_summaries"), false);
  assert.equal(looksLikeSecretToken("scripts/foo/bar.mjs"), false);
  assert.equal(looksLikeSecretToken("tools/libraries"), false);
  const dump = redactSecretsInText(
    '{"category":"undocumented_capability","path":"scripts/misuse.py"}'
  );
  assert.match(dump, /undocumented_capability/);
  assert.match(dump, /scripts\/misuse\.py/);
  assert.doesNotMatch(dump, /undocu…/);
});

test("long mixed opaque blobs still redact", () => {
  const opaque = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789+/==";
  assert.equal(looksLikeSecretToken(opaque), true);
});

test("redact replaces full tokens with preview", () => {
  const out = redactSecretsInText(`save this ${KEY} please`);
  assert.doesNotMatch(out, new RegExp(KEY.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
  assert.match(out, /gsk_te…/);
  assert.equal(valuePreview(KEY), "gsk_te…0xyz");
});

test("sanitizeMessages scrubs content and thinking", () => {
  const msgs = sanitizeMessages([
    { role: "user", content: `key ${VCK}` },
    { role: "assistant", content: "ok", thinking: `saw ${FE}` },
  ]);
  assert.doesNotMatch(msgs[0].content, /vck_FAKE/);
  assert.doesNotMatch(msgs[1].thinking, /fe_oa_testkey/);
});
