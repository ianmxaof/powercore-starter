const assert = require("node:assert/strict");
const path = require("node:path");
const {
  modelLooksVisionCapable,
  compressBounds,
  buildAskUserContent,
  isImageFile,
} = require(path.join(__dirname, "..", "extension", "vincent-image-attach.js"));

assert.equal(modelLooksVisionCapable("gpt-4o-mini"), true);
assert.equal(modelLooksVisionCapable("openai/gpt-4o"), true);
assert.equal(modelLooksVisionCapable("gemini-3.8-flash"), true);
assert.equal(modelLooksVisionCapable("Qwen2-72B"), false);
assert.equal(modelLooksVisionCapable(""), false);

const b = compressBounds();
assert.equal(b.maxEdge, 1280);
assert.ok(b.maxDataUrlChars >= 1.4 * 1024 * 1024);

const vision = buildAskUserContent({
  text: "what?",
  image: { dataUrl: "data:image/jpeg;base64,xx" },
  ocrText: "API KEY abc",
  visionOk: true,
});
assert.ok(Array.isArray(vision));
assert.equal(vision[0].type, "text");
assert.match(vision[0].text, /OCR/);
assert.equal(vision[1].type, "image_url");

const textOnly = buildAskUserContent({
  text: "what?",
  image: { dataUrl: "data:image/jpeg;base64,xx" },
  ocrText: "hi",
  visionOk: false,
});
assert.equal(typeof textOnly, "string");
assert.match(textOnly, /cannot see pixels/i);

assert.equal(isImageFile({ type: "image/png", name: "a.png" }), true);
assert.equal(isImageFile({ type: "application/pdf", name: "a.pdf" }), false);

console.log("vincent-image-attach.test.js: ok");
